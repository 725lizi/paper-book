from __future__ import annotations

import argparse
import concurrent.futures
import os
import threading
import zipfile
from pathlib import Path
from typing import Any

import requests
from tqdm import tqdm


MODELS = {
    "vosk-model-small-cn-0.22": (
        "https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip",
        "vosk-model-small-cn-0.22.zip",
    ),
    "vosk-model-small-en-us-0.15": (
        "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
        "vosk-model-small-en-us-0.15.zip",
    ),
}


def _download_range(
    url: str,
    part_path: Path,
    start: int,
    end: int,
    progress: Any,
    progress_lock: threading.Lock,
) -> None:
    headers = {"Range": f"bytes={start}-{end}"}
    last_error: Exception | None = None
    for _ in range(3):
        try:
            response = requests.get(
                url,
                headers=headers,
                stream=True,
                timeout=(20, 120),
            )
            response.raise_for_status()
            expected = end - start + 1
            written = 0
            with part_path.open("wb") as handle:
                for chunk in response.iter_content(1024 * 128):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    written += len(chunk)
                    with progress_lock:
                        progress.update(len(chunk))
            if written != expected:
                raise IOError(f"分块长度错误：{written} != {expected}")
            return
        except Exception as exc:
            last_error = exc
            with progress_lock:
                progress.update(-part_path.stat().st_size if part_path.exists() else 0)
    raise RuntimeError(f"分块下载失败：{start}-{end}") from last_error


def download(url: str, destination: Path, workers: int = 8) -> None:
    head = requests.head(url, allow_redirects=True, timeout=(20, 60))
    head.raise_for_status()
    total = int(head.headers.get("content-length", 0))
    destination.parent.mkdir(parents=True, exist_ok=True)
    if "bytes" not in head.headers.get("accept-ranges", "") or total <= 0:
        response = requests.get(url, stream=True, timeout=(20, 120))
        response.raise_for_status()
        with destination.open("wb") as handle, tqdm(
            total=total,
            unit="B",
            unit_scale=True,
            desc=destination.name,
        ) as progress:
            for chunk in response.iter_content(1024 * 256):
                if not chunk:
                    continue
                handle.write(chunk)
                progress.update(len(chunk))
        return

    workers = max(1, min(int(workers), 16))
    chunk_size = (total + workers - 1) // workers
    ranges = [
        (start, min(total - 1, start + chunk_size - 1))
        for start in range(0, total, chunk_size)
    ]
    part_paths = [
        destination.with_suffix(destination.suffix + f".part{index}")
        for index in range(len(ranges))
    ]
    for part_path in part_paths:
        if part_path.exists():
            part_path.unlink()
    progress_lock = threading.Lock()
    with tqdm(
        total=total,
        unit="B",
        unit_scale=True,
        desc=destination.name,
    ) as progress:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(
                    _download_range,
                    url,
                    part_path,
                    start,
                    end,
                    progress,
                    progress_lock,
                )
                for part_path, (start, end) in zip(part_paths, ranges)
            ]
            for future in concurrent.futures.as_completed(futures):
                future.result()
    with destination.open("wb") as output:
        for part_path in part_paths:
            with part_path.open("rb") as source:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    output.write(chunk)
            part_path.unlink()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--name",
        default="vosk-model-small-cn-0.22",
        choices=sorted(MODELS),
    )
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--all", action="store_true", help="下载中英文全部模型")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    names = list(MODELS) if args.all else [args.name]
    for name in names:
        url, archive_name = MODELS[name]
        target = root / name
        if target.exists():
            print(f"模型已存在：{target}")
            continue
        archive = root / archive_name
        download(url, archive, workers=args.workers)
        with zipfile.ZipFile(archive) as zipped:
            bad_file = zipped.testzip()
            if bad_file:
                raise RuntimeError(f"模型压缩包损坏：{bad_file}")
            zipped.extractall(root)
        archive.unlink()
        print(f"模型已就绪：{target}")


if __name__ == "__main__":
    main()

