"""HWP 5.0 (.hwp) 본문 텍스트·표 추출기.

HWP 5.0 파일은 OLE 복합 문서이며, 본문은 BodyText/SectionN 스트림에
(보통 raw-deflate 압축된) 레코드 형태로 저장된다.
- HWPTAG_PARA_TEXT: 문단 텍스트(UTF-16LE)
- HWPTAG_TABLE: 표 (행/열 수)
- HWPTAG_LIST_HEADER: 표 셀 시작 (열/행 주소, 병합 크기)
표는 셀 주소를 이용해 행·열 격자로 복원하고, 병합된 셀은 걸친 칸마다 값을 채워
각 행이 혼자서도 읽히도록 만든다.
"""

import struct
import zlib

import olefile

HWPTAG_BEGIN = 0x10
HWPTAG_PARA_HEADER = HWPTAG_BEGIN + 50
HWPTAG_PARA_TEXT = HWPTAG_BEGIN + 51
HWPTAG_LIST_HEADER = HWPTAG_BEGIN + 56
HWPTAG_TABLE = HWPTAG_BEGIN + 61
HWPTAG_EQEDIT = HWPTAG_BEGIN + 72

# 8 wchar(16바이트)를 차지하는 인라인/확장 컨트롤 문자
_WIDE_CONTROLS = {1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23}


def _iter_records(data: bytes):
    pos, n = 0, len(data)
    while pos + 4 <= n:
        (header,) = struct.unpack_from("<I", data, pos)
        pos += 4
        tag = header & 0x3FF
        level = (header >> 10) & 0x3FF
        size = (header >> 20) & 0xFFF
        if size == 0xFFF:
            (size,) = struct.unpack_from("<I", data, pos)
            pos += 4
        yield tag, level, data[pos:pos + size]
        pos += size


def _decode_para_text(payload: bytes) -> str:
    out = []
    i, n = 0, len(payload) // 2
    while i < n:
        (ch,) = struct.unpack_from("<H", payload, i * 2)
        if ch >= 32:
            out.append(chr(ch))
            i += 1
        elif ch in _WIDE_CONTROLS:
            if ch == 9:
                out.append("\t")
            i += 8
        else:
            if ch == 10:
                out.append("\n")
            i += 1
    return "".join(out)


def _decode_equation(payload: bytes) -> str:
    """수식 레코드의 스크립트(예: 'W~=~ {50,000} over {R}')를 읽기 쉬운 한 줄로 바꾼다."""
    (length,) = struct.unpack_from("<H", payload, 4)
    script = payload[6:6 + length * 2].decode("utf-16le", "replace")
    script = script.replace("~", " ").replace("`", " ").replace("#", " ")
    words = [w for w in script.split() if w not in ("rm", "it", "bold")]  # 글꼴 지시어 제거
    text = " ".join(words)
    for src, dst in (("CDOT", "·"), ("TIMES", "×"), ("times", "×"), ("sqrt", "√"), ("LEQ", "≤"),
                     ("GEQ", "≥"), ("leq", "≤"), ("geq", "≥"), ("DEG", "°")):
        text = text.replace(src, dst)
    return text


class _Table:
    def __init__(self, level: int, rows: int, cols: int):
        self.level = level
        self.rows, self.cols = rows, cols
        self.cells = []  # (row, col, rowspan, colspan, text)
        self.cur = None
        self.buf: list[str] = []

    def start_cell(self, payload: bytes):
        self.end_cell()
        col, row, colspan, rowspan = struct.unpack_from("<HHHH", payload, 8)
        self.cur = (row, col, max(rowspan, 1), max(colspan, 1))

    def end_cell(self):
        if self.cur is not None:
            text = " ".join(t.replace("\n", " ").strip() for t in self.buf if t.strip())
            self.cells.append((*self.cur, text))
        self.cur, self.buf = None, []

    def grid(self) -> list[list[str]]:
        self.end_cell()
        rows = max([self.rows] + [r + rs for r, _, rs, _, _ in self.cells])
        cols = max([self.cols] + [c + cs for _, c, _, cs, _ in self.cells])
        g = [[""] * cols for _ in range(rows)]
        for r, c, rs, cs, text in self.cells:
            for i in range(r, r + rs):
                for j in range(c, c + cs):
                    g[i][j] = text
        return [row for row in g if any(row)]


def extract_blocks(path: str) -> list[tuple]:
    """문서 순서대로 블록 목록을 반환한다.

    ("para", 레벨, 텍스트) 또는 ("table", 레벨, 행 목록[list[str]]).
    레벨 0은 본문 문단, 1 이상은 글상자 등 컨트롤 내부 문단이다.
    """
    ole = olefile.OleFileIO(path)
    try:
        header = ole.openstream("FileHeader").read()
        if header[:17] != b"HWP Document File":
            raise ValueError(f"HWP 5.0 문서가 아닙니다: {path}")
        flags = struct.unpack_from("<I", header, 36)[0]
        compressed = bool(flags & 0x1)
        if flags & 0x2:
            raise ValueError(f"암호화된 문서는 지원하지 않습니다: {path}")
        if flags & 0x4:
            raise ValueError(f"배포용 문서는 지원하지 않습니다: {path}")

        sections = sorted(
            (e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText"),
            key=lambda e: int(e[1].replace("Section", "")),
        )
        blocks = []
        for entry in sections:
            raw = ole.openstream(entry).read()
            data = zlib.decompress(raw, -15) if compressed else raw
            stack: list[_Table] = []
            para_level = 0

            def close_table():
                t = stack.pop()
                rows = t.grid()
                if stack and stack[-1].cur is not None:
                    # 셀 안의 표는 부모 셀에 텍스트로 넣는다.
                    stack[-1].buf.extend(" / ".join(r) for r in rows)
                elif rows:
                    blocks.append(("table", t.level, rows))

            for tag, level, payload in _iter_records(data):
                while stack and level < stack[-1].level:
                    close_table()
                if tag == HWPTAG_TABLE:
                    _, rows, cols = struct.unpack_from("<IHH", payload, 0)
                    stack.append(_Table(level, rows, cols))
                elif tag == HWPTAG_LIST_HEADER and stack and level == stack[-1].level:
                    stack[-1].start_cell(payload)
                elif tag == HWPTAG_PARA_HEADER:
                    para_level = level
                elif tag == HWPTAG_EQEDIT:
                    eq = _decode_equation(payload)
                    if len(eq) < 5:  # 'W', 'R' 같은 변수 기호는 본문에 이미 있다
                        continue
                    eq = f"[수식: {eq}]"
                    if stack and stack[-1].cur is not None:
                        stack[-1].buf.append(eq)
                    elif blocks and blocks[-1][0] == "para":
                        kind, lvl, text = blocks[-1]
                        blocks[-1] = (kind, lvl, f"{text} {eq}")
                    else:
                        blocks.append(("para", para_level, eq))
                elif tag == HWPTAG_PARA_TEXT:
                    text = _decode_para_text(payload).strip()
                    if not text:
                        continue
                    if stack and stack[-1].cur is not None and level > stack[-1].level:
                        stack[-1].buf.append(text)
                    else:
                        blocks.append(("para", para_level, text))
            while stack:
                close_table()
        return blocks
    finally:
        ole.close()


if __name__ == "__main__":
    import sys

    for kind, lvl, content in extract_blocks(sys.argv[1])[: int(sys.argv[2]) if len(sys.argv) > 2 else 80]:
        if kind == "table":
            print("  " * lvl + "[표]")
            for row in content:
                print("  " * lvl + "| " + " | ".join(row) + " |")
        else:
            print(("  " * lvl) + content)
