"""번역 누락 점검: STR 에 있는데 ja/zh 표에 없는 키, 표에만 있는 키, 자리표시자가 다른 키를 출력한다.
다른 브랜치를 병합해 STR 이 늘어난 뒤 실행: uv run python scripts/i18n_missing.py  (누락이 있으면 종료 코드 1)"""
import string
import sys

from oneview.ui import i18n
from oneview.ui.i18n_ja import STR as JA
from oneview.ui.i18n_zh import STR as ZH


def fields(s):
    return {f for _, f, _, _ in string.Formatter().parse(s) if f is not None}


bad = 0
for code, tbl in (("ja", JA), ("zh", ZH)):
    missing = [k for k in i18n.STR if k not in tbl]
    stray = [k for k in tbl if k not in i18n.STR]
    ph = [k for k in tbl if k in i18n.STR and fields(tbl[k]) != fields(i18n.STR[k][0])]
    print(f"[{code}] 번역 {len(tbl)}/{len(i18n.STR)}  누락 {len(missing)}  남는 키 {len(stray)}  자리표시자 다름 {len(ph)}")
    for title, ks in (("누락", missing), ("남는 키", stray), ("자리표시자", ph)):
        for k in ks:
            print(f"  {title}: {k}  |  {i18n.STR[k][0] if k in i18n.STR else ''}")
    bad += len(missing) + len(stray) + len(ph)
sys.exit(1 if bad else 0)
