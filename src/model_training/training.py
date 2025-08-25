import hydra
import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torchmetrics
from accelerate import Accelerator
from omegaconf import DictConfig
from torch.utils.data import DataLoader, Dataset
from torch.utils.tensorboard import SummaryWriter

# ESM2 임베딩을 위한 huggingface transformers 사용 예시
from transformers import EsmModel, EsmTokenizer

from models import Pep2FragBiLSTM


def normalize_frag(frag):
    frag = np.array(frag)
    frag = np.log1p(frag)  # log(1 + x)
    maxv = frag.max() if frag.max() > 0 else 1.0
    frag = frag / maxv
    return frag.tolist()


class Pep2FragDataset(Dataset):
    def __init__(self, path):
        self.samples = []
        self.max_len = 0
        if path.endswith(".parquet"):
            df = pd.read_parquet(path)
            for _, row in df.iterrows():
                seq = row["sequence"]
                charge = int(row["charge"])
                frag = [float(x) for x in row["ion_intensity"].split(",")]
                self.samples.append((seq, charge, frag))
                self.max_len = max(self.max_len, len(frag))
        else:
            with open(path) as f:
                col = []
                for line in f:
                    if not col:
                        col = line.strip().split("\t")
                        continue
                    row = dict(zip(col, line.strip().split("\t")))
                    precursor = row["precursor_id"]
                    frag_str = row["ion_intensity"]
                    appearance = row["total_mzml_count"]
                    if appearance < 2:
                        continue
                    seq, charge = precursor[:-1], int(precursor[-1])
                    frag = [float(x) for x in frag_str.split(",")]
                    self.samples.append((seq, charge, frag))
                    self.max_len = max(self.max_len, len(frag))

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        seq, charge, frag = self.samples[idx]
        frag = normalize_frag(frag)
        padded = frag + [0.0] * (self.max_len - len(frag))
        mask = [1.0] * len(frag) + [0.0] * (self.max_len - len(frag))
        return seq, charge, torch.tensor(padded), torch.tensor(mask)


class Pep2FragModel(nn.Module):
    def __init__(self, esm_model_name, d_model=512, nhead=8, num_layers=4, out_dim=30, charge_dim=64):
        super().__init__()
        self.esm = EsmModel.from_pretrained(esm_model_name)
        self.tokenizer = EsmTokenizer.from_pretrained(esm_model_name)
        self.charge_embed = nn.Embedding(10, charge_dim)  # 1~9 charge 가정

        esm_hidden = self.esm.config.hidden_size  # 예: 640
        self.proj = nn.Linear(esm_hidden + charge_dim, d_model)

        self.encoder = nn.TransformerEncoder(nn.TransformerEncoderLayer(d_model, nhead), num_layers)
        self.head = nn.Linear(d_model, out_dim)

    def forward(self, pep_seqs, charges):
        # pep_seqs: list[str], charges: tensor[int]
        tokens = self.tokenizer(pep_seqs, return_tensors="pt", padding=True, truncation=False)
        tokens = {k: v.to(self.esm.device) for k, v in tokens.items()}

        with torch.no_grad():
            esm_vec = self.esm(**tokens).last_hidden_state[:, 0, :]  # CLS

        charge_vec = self.charge_embed(charges.to(self.esm.device))  # shape: [B, charge_dim]
        x = torch.cat([esm_vec, charge_vec], dim=-1)  # [B, H+charge_dim]
        x = self.proj(x).unsqueeze(1)  # [B, 1, d_model]

        x = self.encoder(x)
        out = self.head(x.squeeze(1))  # [B, out_dim]
        return out


# class Pep2FragModel(nn.Module):
#     def __init__(self, esm_model_name, d_model=512, nhead=8, num_layers=4, out_dim=30, charge_dim=64):
#         super().__init__()
#         self.esm = EsmModel.from_pretrained(esm_model_name)
#         self.tokenizer = EsmTokenizer.from_pretrained(esm_model_name)
#         self.charge_embed = nn.Embedding(10, charge_dim)  # 1~9 charge 가정

#         esm_hidden = self.esm.config.hidden_size  # 예: 640, 1280 등
#         self.proj = nn.Linear(esm_hidden + charge_dim, d_model)
#         self.head = nn.Linear(d_model, out_dim)

#     def forward(self, pep_seqs, charges):
#         # pep_seqs: list[str], charges: tensor[int]
#         tokens = self.tokenizer(pep_seqs, return_tensors="pt", padding=True, truncation=False)
#         tokens = {k: v.to(self.esm.device) for k, v in tokens.items()}

#         with torch.no_grad():
#             esm_vec = self.esm(**tokens).last_hidden_state[:, 0, :]  # [B, esm_hidden], CLS 벡터

#         charge_vec = self.charge_embed(charges.to(self.esm.device))  # [B, charge_dim]
#         x = torch.cat([esm_vec, charge_vec], dim=-1)  # [B, esm_hidden+charge_dim]
#         x = self.proj(x)  # [B, d_model]
#         out = self.head(x)  # [B, out_dim]
#         return out


# def pcc_loss(pred, target, mask):
#     # mask: 0/1, shape [B, L]
#     pred = pred * mask
#     target = target * mask
#     pred_mean = pred.sum(dim=1, keepdim=True) / mask.sum(dim=1, keepdim=True).clamp(min=1)
#     target_mean = target.sum(dim=1, keepdim=True) / mask.sum(dim=1, keepdim=True).clamp(min=1)
#     pred_centered = pred - pred_mean
#     target_centered = target - target_mean
#     numerator = (pred_centered * target_centered * mask).sum(dim=1)
#     denominator = (
#         ((pred_centered**2) * mask).sum(dim=1).sqrt() * ((target_centered**2) * mask).sum(dim=1).sqrt()
#     ).clamp(min=1e-8)
#     pcc = numerator / denominator
#     return 1 - pcc.mean()  # PCC 최대화 → loss 최소화


def pcc_loss(pred, target, mask, eps=1e-6, weighted=True):
    """
    pred, target, mask: [B, L], mask in {0,1} (or bool)
    returns scalar loss = 1 - mean_PCC  (길이 가중 평균 옵션)
    """
    if mask.dtype != pred.dtype:
        mask = mask.to(pred.dtype)

    # 유효 길이
    n = mask.sum(dim=1)  # [B]
    valid = n >= 2
    if not valid.any():
        return pred.new_tensor(1.0)

    # 마스크된 평균/제곱평균
    def masked_mean(x):
        return (x * mask).sum(dim=1) / (n + eps)

    x = pred.float()
    y = target.float()

    Ex = masked_mean(x)  # [B]
    Ey = masked_mean(y)
    Ex2 = masked_mean(x * x)
    Ey2 = masked_mean(y * y)
    Exy = masked_mean(x * y)

    varx = (Ex2 - Ex * Ex).clamp_min(0.0)  # [B]
    vary = (Ey2 - Ey * Ey).clamp_min(0.0)
    cov = Exy - Ex * Ey

    denom = (varx.sqrt() * vary.sqrt()).clamp_min(eps)
    pcc = cov / denom

    # 유효 샘플만 사용
    pcc = pcc[valid]
    n_valid = n[valid]

    if weighted:
        w = n_valid / (n_valid.sum() + eps)  # 길이 가중치
        mean_pcc = (w * pcc).sum()
    else:
        mean_pcc = pcc.mean()

    return (1.0 - mean_pcc).to(pred.dtype)


def mixed_pcc_mae_loss(pred, target, mask, lam=0.5):
    m = mask.bool()
    p = pred[m].float()
    t = target[m].float()
    if p.numel() < 2:
        return pred.new_tensor(1.0)
    # PCC 부분
    loss_pcc = pcc_loss(pred, target, mask, weighted=True)
    # MAE 부분
    loss_mae = (p - t).abs().mean()
    return lam * loss_pcc + (1.0 - lam) * loss_mae


@hydra.main(config_path="../../hydra_conf", config_name="config")
def main(cfg: DictConfig):
    accelerator = Accelerator()
    writer = SummaryWriter()

    # 데이터
    train_ds = Pep2FragDataset(cfg.data.train_csv)
    val_ds = Pep2FragDataset(cfg.data.val_csv)
    val_ds.max_len = train_ds.max_len
    train_loader = DataLoader(train_ds, batch_size=cfg.train.batch_size, shuffle=True)
    val_loader = DataLoader(val_ds, batch_size=cfg.train.batch_size)

    # 모델
    model = Pep2FragBiLSTM(
        esm_model_name=cfg.model.esm_model,
        d_model=cfg.model.d_model,
        nhead=cfg.model.nhead,
        num_layers=cfg.model.num_layers,
        out_dim=train_ds.max_len,
        charge_dim=cfg.model.charge_dim,
    )

    optimizer = torch.optim.AdamW(model.parameters(), lr=cfg.train.lr)
    out_dim = train_ds.max_len
    # pcc = torchmetrics.PearsonCorrCoef(num_outputs=out_dim).to(accelerator.device)
    # mae = torchmetrics.MeanAbsoluteError().to(accelerator.device)

    model, optimizer, train_loader, val_loader = accelerator.prepare(model, optimizer, train_loader, val_loader)

    # 학습
    for epoch in range(cfg.train.epochs):
        # pcc.reset()
        # mae.reset()
        model.train()
        all_train_preds, all_train_targets, all_train_masks = [], [], []
        for pep, charge, frag, mask in train_loader:
            pred = model(pep, charge)
            target = frag.to(accelerator.device)
            mask = mask.to(accelerator.device)
            loss = mixed_pcc_mae_loss(pred, target, mask)
            accelerator.backward(loss)
            optimizer.step()
            optimizer.zero_grad()

            # training 중에도 예측값들을 수집
            all_train_preds.append(pred)
            all_train_targets.append(target)
            all_train_masks.append(mask)

        # training 메트릭 계산
        all_train_preds = torch.cat(all_train_preds)
        all_train_targets = torch.cat(all_train_targets)
        all_train_masks = torch.cat(all_train_masks)

        # mask 적용 (flatten 후 mask==1인 값만)
        train_mask_flat = all_train_masks.bool().view(-1)
        train_preds_flat = all_train_preds.view(-1)[train_mask_flat]
        train_targets_flat = all_train_targets.view(-1)[train_mask_flat]

        # training PCC/MAE 계산
        train_pcc = torchmetrics.functional.pearson_corrcoef(train_preds_flat, train_targets_flat)
        train_mae = torchmetrics.functional.mean_absolute_error(train_preds_flat, train_targets_flat)

        writer.add_scalar("train/pcc_mean", train_pcc.item(), epoch)
        writer.add_scalar("train/mae", train_mae.item(), epoch)

        # 검증
        model.eval()
        all_preds, all_targets, all_masks = [], [], []
        with torch.no_grad():
            for pep, charge, frag, mask in val_loader:
                pred = model(pep, charge)
                target = frag.to(accelerator.device)
                mask = mask.to(accelerator.device)
                all_preds.append(pred)
                all_targets.append(target)
                all_masks.append(mask)
        all_preds = torch.cat(all_preds)
        all_targets = torch.cat(all_targets)
        all_masks = torch.cat(all_masks)

        # mask 적용 (flatten 후 mask==1인 값만)
        mask_flat = all_masks.bool().view(-1)
        preds_flat = all_preds.view(-1)[mask_flat]
        targets_flat = all_targets.view(-1)[mask_flat]

        # 단일 PCC/MAE (전체 평균)
        val_pcc = torchmetrics.functional.pearson_corrcoef(preds_flat, targets_flat)
        val_mae = torchmetrics.functional.mean_absolute_error(preds_flat, targets_flat)

        writer.add_scalar("val/pcc_mean", val_pcc.item(), epoch)
        writer.add_scalar("val/mae", val_mae.item(), epoch)
        print(
            f"Epoch {epoch}: Train PCC={train_pcc.item():.3f}, Train MAE={train_mae.item():.3f}, Val PCC={val_pcc.item():.3f}, Val MAE={val_mae.item():.3f}"
        )
    # 저장
    accelerator.wait_for_everyone()
    if accelerator.is_main_process:
        torch.save(model.state_dict(), "pep2frag_model.pt")


if __name__ == "__main__":
    main()
