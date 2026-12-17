import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import fmean
from zipfile import ZipFile

PRODUCT_DIR = Path(__file__).resolve().parent
SENSORS = {
    "flow_mean_l_min": ("FS1", 600),
    "pressure_mean_bar": ("PS1", 6000),
    "motor_power_mean_w": ("EPS1", 6000),
    "temperature_mean_c": ("TS1", 60),
    "vibration_mean_mm_s": ("VS1", 60),
}
REQUEST_CYCLES = (2181, 2094)


def cycle_means(archive: ZipFile, sensor: str, samples: int) -> list[float]:
    means = []
    with archive.open(f"{sensor}.txt") as stream:
        for cycle, line in enumerate(stream, start=1):
            values = line.split()
            if len(values) != samples:
                raise ValueError(f"Expected {samples} readings for {sensor} in cycle {cycle}")
            means.append(round(fmean(map(float, values)), 6))
    return means


def prepare(source: Path, destination: Path) -> None:
    expected = (PRODUCT_DIR / "source.sha256").read_text(encoding="ascii").strip()
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("Unexpected SHA-256 for the UCI hydraulic systems archive")
        stream.seek(0)
        with ZipFile(stream) as archive:
            columns = [cycle_means(archive, sensor, count) for sensor, count in SENSORS.values()]
            with archive.open("profile.txt") as profile:
                severity = [int(line.split()[2]) for line in profile]

    if len(severity) != 2205 or set(severity) != {0, 1, 2}:
        raise ValueError("Unexpected pump leakage labels")
    rows = list(zip(*columns, strict=True))
    requests = [dict(zip(SENSORS, rows[cycle - 1], strict=True)) for cycle in REQUEST_CYCLES]
    destination.mkdir(parents=True, exist_ok=True)
    with (destination / "cycles.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow([*SENSORS, "pump_leak"])
        for cycle, (values, label) in enumerate(zip(rows, severity, strict=True), start=1):
            if cycle not in REQUEST_CYCLES:
                writer.writerow([*values, int(label > 0)])
    (destination / "requests.json").write_text(
        json.dumps(requests, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the pump leak dataset from UCI 447")
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output-dir", type=Path, default=PRODUCT_DIR)
    args = parser.parse_args()
    prepare(args.archive, args.output_dir)


if __name__ == "__main__":
    main()
