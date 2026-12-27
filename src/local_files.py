"""로컬 작업 파일을 완성한 뒤 교체한다."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def write_text_atomically(path: Path, content: str) -> None:
    stream = NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
