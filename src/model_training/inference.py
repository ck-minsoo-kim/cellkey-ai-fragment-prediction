import torch
from model import Pep2FragDataset, Pep2FragModel  # 이미 정의된 것 사용
from omegaconf import OmegaConf
from torch.utils.data import DataLoader


def inference(cfg_path="config/config.yaml", model_path="pep2frag_model.pt", test_csv="test.csv"):
    cfg = OmegaConf.load(cfg_path)
    test_ds = Pep2FragDataset(test_csv)
    test_loader = DataLoader(test_ds, batch_size=cfg.train.batch_size)

    model = Pep2FragModel(
        esm_model_name=cfg.model.esm_model,
        d_model=cfg.model.d_model,
        nhead=cfg.model.nhead,
        num_layers=cfg.model.num_layers,
        out_dim=test_ds.max_len,
        charge_dim=cfg.model.charge_dim,
    )
    model.load_state_dict(torch.load(model_path, map_location="cpu"))
    model.eval()

    all_preds = []
    with torch.no_grad():
        for pep, charge, _, _ in test_loader:
            pred = model(pep, charge)  # [B, out_dim]
            all_preds.extend(pred.cpu().tolist())

    # 저장: test_preds.tsv
    with open("test_preds.tsv", "w") as f:
        for pred in all_preds:
            f.write(",".join([f"{x:.4f}" for x in pred]) + "\n")

    print(f"Saved {len(all_preds)} predictions to test_preds.tsv")


if __name__ == "__main__":
    inference()
