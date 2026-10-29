"""HWP 설계기준 문서를 조항 단위 청크로 나눠 data/chunks.jsonl 로 저장한다.

사용법: python build_index.py [HWP 폴더] [출력 파일]
"""

import glob
import json
import os
import re
import sys

from hwp_parser import extract_blocks
from rag import DATA_DIR

MAX_CHARS = 1200  # 청크 최대 길이(초과 시 문단 경계에서 분할)

# '4.2.3 강화노반', '1.6. 설계 고려사항', '4.설계' 모두 허용
HEADING_RE = re.compile(r"^(\d+(?:\.\d+){0,3})(?:\.\s*|\s+)([^\d\s].{0,58})$")
BACK_MATTER = ("집필위원", "자문위원")
SENTENCE_RE = re.compile(r"[\"“”'‘’,:]|함은|(다|함|음|것)\.?$")
CODE_RE =re.compile(r"KDS\s*(\d{2})\s*(\d{2})\s*(\d{2})")
VERSION_RE = re.compile(r"KDS\s*\d{2}\s*\d{2}\s*\d{2}\s*:\s*(\d{4})")

FIELDS = {
    "47 00": "총칙", "47 10": "노반", "47 20": "궤도", "47 30": "전철전력",
    "47 40": "신호", "47 50": "정보통신", "47 60": "시스템 인터페이스",
    "47 70": "건축", "47 80": "연계교통", "47 90": "설치·유지관리",
}


def _is_next_heading(path: list[int], nums: list[int]) -> bool:
    """nums 가 현재 조항 번호(path) 다음에 올 수 있는 번호인지 검사한다.

    본문 안의 '1. ...' 같은 목록 항목을 조항 제목으로 오인하지 않기 위함.
    """
    # 하위 조항 시작 (예: 4.2 -> 4.2.1)
    if nums == path + [1]:
        return True
    # 같은 레벨 또는 상위 레벨의 다음 번호 (예: 4.2.3 -> 4.2.4, 4.3, 5)
    k = len(nums)
    if k <= len(path) and nums[:-1] == path[: k - 1] and nums[-1] == path[k - 1] + 1:
        return True
    # 상위 제목이 누락된 경우 (예: '1. 일반사항' 없이 바로 '1.1 목적')
    return k > 1 and nums[-1] == 1 and _is_next_heading(path, nums[:-1])


def _is_running_header(level: int, text: str) -> bool:
    """머리말/꼬리말(예: '흙구조물   KDS 47 10 25 : 2021')인지 판별한다."""
    if level == 0 or len(text) >= 120 or text.rstrip(".").endswith("다"):
        return False
    return text.startswith("KDS") or bool(VERSION_RE.search(text))


def _render_table(rows: list[list[str]]) -> list[str]:
    """표를 '| a | b |' 행으로 바꾸고, 길면 머리행을 반복해 여러 덩어리로 나눈다."""
    lines = []
    for row in rows:
        cells = [c for c in row]
        if len(set(cells)) == 1:  # 한 행 전체가 병합된 주석 행
            lines.append(cells[0])
        else:
            lines.append("| " + " | ".join(cells) + " |")
    if len(rows[0]) == 1:  # 1열짜리 표는 그냥 문단으로
        return lines
    # 첫 열 값이 같은 위 두 행은 2단 머리행으로 본다.
    n_head = 2 if len(rows) > 2 and rows[0][0] == rows[1][0] and rows[0] != rows[1] else 1
    head, body = lines[:n_head], lines[n_head:]
    groups, buf = [], list(head)
    for line in body:
        if len(buf) > n_head and sum(map(len, buf)) + len(line) > MAX_CHARS:
            groups.append("\n".join(buf))
            buf = list(head)
        buf.append(line)
    groups.append("\n".join(buf))
    return groups


def parse_document(path: str) -> dict:
    name = os.path.splitext(os.path.basename(path))[0]
    m = CODE_RE.search(name)
    code = f"KDS {m.group(1)} {m.group(2)} {m.group(3)}"
    title = name[m.end():].replace("_수정", "").strip()
    blocks = extract_blocks(path)

    version = None
    sections = []  # (번호, 제목 경로, [본문 줄])
    path_nums: list[int] = []
    titles: dict[int, str] = {}
    current = None  # 첫 조항 제목 이전(표지·연혁·목차)은 버린다.

    def find_version(text: str):
        vm = VERSION_RE.search(text)
        if vm and code.replace(" ", "") in text.replace(" ", ""):
            return vm.group(1)
        return None

    # 판(연도)은 표지(첫 조항 이전)에서 찾는다. 본문 머리말에는 옛 연도가 남아 있는 문서가 있다.
    for kind, _, content in blocks:
        texts = [" ".join(r) for r in content] if kind == "table" else [content]
        if kind == "para" and HEADING_RE.match(content):
            break
        version = next((v for v in map(find_version, texts) if v), None)
        if version:
            break

    for kind, level, content in blocks:
        if kind == "table":
            if content[0][0].startswith(BACK_MATTER):
                break  # 집필위원 등 뒷부분 명단
            if current is not None:
                current[2].extend(_render_table(content))
            continue

        text = content
        if version is None:
            version = find_version(text)
        if text.startswith(BACK_MATTER):
            break

        hm = HEADING_RE.match(text) if level == 0 else None
        if hm and SENTENCE_RE.search(hm.group(2)):
            hm = None  # 번호 붙은 문장(목록 항목)은 제목이 아님
        if hm:
            nums = [int(x) for x in hm.group(1).split(".")]
            if _is_next_heading(path_nums, nums):
                if current is not None:
                    sections.append(current)
                path_nums = nums
                titles = {k: v for k, v in titles.items() if k < len(nums)}
                titles[len(nums)] = hm.group(2).strip()
                label = " > ".join(titles[k] for k in sorted(titles))
                current = (hm.group(1), label, [])
                continue

        if current is None or _is_running_header(level, text):
            continue
        current[2].append(text.replace("\n", " ") if level > 0 else text)
    if current is not None:
        sections.append(current)

    return {
        "code": code,
        "title": title,
        "version": version,
        "field": FIELDS.get(code[4:9], "기타"),
        "sections": sections,
    }


def _split(lines: list[str]) -> list[str]:
    # 표처럼 한 줄이 지나치게 긴 경우 먼저 잘라 둔다.
    pieces = []
    for line in lines:
        while len(line) > MAX_CHARS:
            cut = line.rfind(" | ", 0, MAX_CHARS)
            cut = cut + 3 if cut > MAX_CHARS // 2 else MAX_CHARS
            pieces.append(line[:cut])
            line = line[cut:]
        pieces.append(line)

    parts, buf, size = [], [], 0
    for line in pieces:
        if buf and size + len(line) > MAX_CHARS:
            parts.append("\n".join(buf))
            buf, size = [buf[-1]], len(buf[-1])  # 한 문단 겹치기
        buf.append(line)
        size += len(line)
    if buf:
        parts.append("\n".join(buf))
    return parts


def build_chunks(doc: dict) -> list[dict]:
    chunks = []
    for number, label, lines in doc["sections"]:
        body = [ln for ln in lines if ln.strip() and ln.strip().rstrip(".") != "내용 없음"]
        if not body:
            continue
        for i, text in enumerate(_split(body)):
            chunks.append({
                "id": f"{doc['code']}#{number or '0'}#{i}",
                "code": doc["code"],
                "title": doc["title"],
                "version": doc["version"],
                "field": doc["field"],
                "section": number,
                "section_title": label,
                "text": text,
            })
    return chunks


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else str(DATA_DIR / "hwp")
    out = sys.argv[2] if len(sys.argv) > 2 else str(DATA_DIR / "chunks.jsonl")
    files = sorted(glob.glob(os.path.join(src, "*.hwp")))
    total = 0
    with open(out, "w", encoding="utf-8") as f:
        for path in files:
            doc = parse_document(path)
            chunks = build_chunks(doc)
            for c in chunks:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
            total += len(chunks)
            print(f"{doc['code']} {doc['title']} ({doc['version']}): {len(chunks)} chunks")
    print(f"\n{len(files)} documents -> {total} chunks -> {out}")


if __name__ == "__main__":
    main()
