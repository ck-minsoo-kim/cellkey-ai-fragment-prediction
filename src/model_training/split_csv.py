import csv
import random


def split_csv(input_path="mzml_ecoli.csv", train_ratio=0.9):
    with open(input_path, newline="") as f:
        reader = list(csv.reader(f))
    header = reader[0]
    data_lines = reader[1:]
    random.shuffle(data_lines)
    n = int(len(data_lines) * train_ratio)
    train_lines = data_lines[:n]
    val_lines = data_lines[n:]

    with open("train.tsv", "w", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(header)
        writer.writerows(train_lines)
    with open("val.tsv", "w", newline="") as f:
        writer = csv.writer(f, delimiter="\t")
        writer.writerow(header)
        writer.writerows(val_lines)

    print(f"Train: {len(train_lines)}, Val: {len(val_lines)}")


if __name__ == "__main__":
    import sys

    split_csv(sys.argv[1])
