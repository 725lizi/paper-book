"""从组委会素材 zip 里抽取几段官方 Query 音频，供语音基准测试使用（本地、不入库）。

zip 里的中文目录名在 Windows 上可能被解成乱码，所以不靠目录名判断中英文：
按目录名排序后，前一半是中文绘本、后一半是英文绘本（素材固定为 3+3 本）。
"""
import sys
import zipfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ZIP = Path(r"C:\Users\CuiMY\Desktop\纸书智伴企业预选赛绘本素材.zip")
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "test_voice"

z = zipfile.ZipFile(ZIP)
names = [n for n in z.namelist() if n.lower().endswith(".wav") and "__MACOSX" not in n]
groups: dict[str, list[str]] = {}
for name in names:
    groups.setdefault(name.rsplit("/", 1)[0], []).append(name)

folders = sorted(groups)
half = len(folders) // 2
print(f"共 {len(folders)} 个绘本目录，前 {half} 个按中文、其余按英文处理")

if OUT.exists():
    for old in OUT.rglob("*.wav"):
        old.unlink()

picked = 0
for index, folder in enumerate(folders):
    label = "zh" if index < half else "en"
    target_dir = OUT / label
    target_dir.mkdir(parents=True, exist_ok=True)
    book = f"{index + 1:02d}"
    for order, name in enumerate(sorted(groups[folder])[:3], start=1):
        target = target_dir / f"{label}{book}_q{order}.wav"
        target.write_bytes(z.read(name))
        picked += 1

print(f"抽取完成：{picked} 个文件 → {OUT}")
for path in sorted(OUT.rglob("*.wav")):
    print(f"  {path.relative_to(ROOT)}  {path.stat().st_size} B")