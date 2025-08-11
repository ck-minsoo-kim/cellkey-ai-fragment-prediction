import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.nn.utils.rnn import pack_padded_sequence, pad_packed_sequence


class Pep2FragBiLSTM(nn.Module):
    """
    Drop-in replacement for Pep2FragModel:
      - Input: pep_seqs (list[str]), charges (LongTensor[B])
      - Output: Tensor[B, out_dim]
    Internals:
      - One-hot AA + broadcasted charge embedding -> BiLSTM -> pooled -> Linear(out_dim)
    """

    def __init__(
        self,
        esm_model_name=None,
        d_model=512,
        nhead=8,
        num_layers=2,
        out_dim=30,
        charge_dim=64,
        lstm_hidden=256,
        lstm_layers=2,
        dropout=0.1,
        use_last_hidden=True,
    ):
        super().__init__()

        # Amino acid vocab (basic 20 + 'X' for unknown). Padding token = '-'.
        aa_list = list("ACDEFGHIKLMNPQRSTVWY")
        self.pad_token = "-"
        self.unk_token = "X"
        self.vocab = {self.pad_token: 0, self.unk_token: 1}
        for i, aa in enumerate(aa_list, start=2):
            self.vocab[aa] = i
        self.vocab_size = len(self.vocab)  # 22 (1 pad + 1 unk + 20 AAs)

        # Charge embedding (1~9 가정)
        self.charge_embed = nn.Embedding(10, charge_dim)  # idx 0은 미사용, 1~9

        # 입력 차원 = one-hot(=vocab_size) + charge_dim
        self.input_dim = self.vocab_size + charge_dim

        # BiLSTM
        self.lstm = nn.LSTM(
            input_size=self.input_dim,
            hidden_size=lstm_hidden,
            num_layers=lstm_layers,
            dropout=dropout if lstm_layers > 1 else 0.0,
            bidirectional=True,
            batch_first=True,
        )

        self.dropout = nn.Dropout(dropout)

        # Pooling 후 projection → out_dim
        # use_last_hidden=True: 양방향 마지막 hidden concat 사용 (2*lstm_hidden)
        # False: time-dim 평균 풀링
        self.use_last_hidden = use_last_hidden
        pooled_dim = 2 * lstm_hidden

        self.proj = nn.Linear(pooled_dim, d_model)
        self.head = nn.Linear(d_model, out_dim)

    # --- helpers ---
    def _seqs_to_indices(self, seqs):
        # map chars to indices, use unk for unknown AA
        idx_seqs = []
        lengths = []
        for s in seqs:
            idx = [self.vocab.get(ch, self.vocab[self.unk_token]) for ch in s]
            idx_seqs.append(torch.tensor(idx, dtype=torch.long))
            lengths.append(len(idx))
        return idx_seqs, torch.tensor(lengths, dtype=torch.long)

    def _pad_batch(self, idx_seqs):
        # left-justified, pad on the right with pad_index=0
        pad_idx = self.vocab[self.pad_token]
        max_len = max(x.size(0) for x in idx_seqs) if idx_seqs else 0
        B = len(idx_seqs)
        batch = torch.full((B, max_len), pad_idx, dtype=torch.long)
        for i, seq in enumerate(idx_seqs):
            L = seq.size(0)
            batch[i, :L] = seq
        return batch  # [B, Lmax] (Long)

    def forward(self, pep_seqs, charges):
        """
        pep_seqs: list[str]
        charges : LongTensor[B]
        returns : Tensor[B, out_dim]
        """
        device = next(self.parameters()).device

        # 1) indices & lengths
        idx_seqs, lengths = self._seqs_to_indices(pep_seqs)  # list[Tensor[L]], Tensor[B]
        if len(idx_seqs) == 0:
            return torch.empty(0, self.head.out_features, device=device)

        lengths = lengths.to(device)
        x_idx = self._pad_batch(idx_seqs).to(device)  # [B, Lmax]

        # 2) one-hot
        # one_hot: [B, Lmax, vocab_size]
        x_oh = F.one_hot(x_idx, num_classes=self.vocab_size).float()

        # 3) charge embedding broadcast to all timesteps
        ch = self.charge_embed(charges.to(device))  # [B, charge_dim]
        ch = ch.unsqueeze(1).expand(x_oh.size(0), x_oh.size(1), ch.size(-1))  # [B, Lmax, C]

        x = torch.cat([x_oh, ch], dim=-1)  # [B, Lmax, vocab_size+charge_dim]

        # 4) pack for variable-length LSTM
        # sort by lengths (required by pack_padded_sequence with enforce_sorted=True)
        lengths_sorted, sort_idx = torch.sort(lengths, descending=True)
        x_sorted = x.index_select(0, sort_idx)

        packed = pack_padded_sequence(x_sorted, lengths_sorted.cpu(), batch_first=True, enforce_sorted=True)
        packed_out, (hn, cn) = self.lstm(packed)
        out_sorted, _ = pad_packed_sequence(packed_out, batch_first=True)  # [B, Lmax, 2*hidden] (padded)

        # 5) recover original order
        inv_idx = torch.empty_like(sort_idx)
        inv_idx[sort_idx] = torch.arange(sort_idx.size(0), device=device)
        out = out_sorted.index_select(0, inv_idx)  # [B, Lmax, 2*hidden]
        lengths = lengths.index_select(0, inv_idx)
        hn = hn.index_select(1, inv_idx)  # [num_layers*2, B, hidden]

        # 6) pooling to get [B, 2*hidden]
        if self.use_last_hidden:
            # take last layer’s forward/backward hidden and concat
            # hn shape: [layers*directions, B, hidden]
            # last layer forward = hn[-2], backward = hn[-1]
            h_f = hn[-2] if self.lstm.bidirectional else hn[-1]
            h_b = hn[-1] if self.lstm.bidirectional else torch.zeros_like(h_f)
            pooled = torch.cat([h_f, h_b], dim=-1)  # [B, 2*hidden]
        else:
            # masked mean over time
            B, Lmax, H2 = out.shape
            mask = torch.arange(Lmax, device=device).unsqueeze(0) < lengths.unsqueeze(1)  # [B,Lmax]
            mask = mask.unsqueeze(-1)  # [B,Lmax,1]
            out_masked = out * mask  # zeros on padded
            sum_t = out_masked.sum(dim=1)  # [B, 2*hidden]
            denom = lengths.clamp_min(1).unsqueeze(1)  # [B,1]
            pooled = sum_t / denom

        pooled = self.dropout(pooled)
        feat = self.proj(pooled)  # [B, d_model]
        feat = F.relu(feat)
        feat = self.dropout(feat)
        out_vec = self.head(feat)  # [B, out_dim]
        return out_vec
