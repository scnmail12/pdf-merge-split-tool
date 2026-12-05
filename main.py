"""AI PDF 도구 시작 파일: `python main.py` 로 창을 띄운다. 불러오기만 하면 창을 띄우지 않는다."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from pdftool import __version__ as VERSION  # noqa: E402

if __name__ == "__main__":
    from pdftool.app import main
    main()
