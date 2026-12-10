"""The synthetic test corpus (made during the spike, SPIKE.md): three small Korean PDFs of a fictional company, and a writer for test PDFs.

Test data, not the project's corpus: tests build these PDFs in a temporary folder, so replacing corpus/ with real
documents does not break the tests. Two things are deliberate:
- 취업규칙.pdf has an empty page 2, so a parser that drops empty pages would shift the numbers of the pages after it;
- file names are Korean, so the NFC handling of `source` and `targets[].file` is exercised.
tests/data/pages.jsonl is what labkit_ko.pdfparse extracted from them (and tests/data/golden.jsonl the golden set over it).

    python tests/synthetic.py corpus/raw      # writes the three PDFs into a folder
"""

import sys
from pathlib import Path

import pymupdf

FONT = Path("C:/Windows/Fonts/malgun.ttf")

DOCS = {
    "취업규칙.pdf": [
        "제1장 근무시간\n"
        "회사의 정규 근무시간은 평일 오전 9시부터 오후 6시까지이며, 점심시간은 낮 12시부터 오후 1시까지이다. "
        "집중 근무시간은 오전 10시부터 오후 4시까지로, 이 시간에는 모든 직원이 연락 가능한 상태여야 한다. "
        "재택근무를 하려는 직원은 전날 오후 5시까지 팀장에게 신청해야 한다.",
        "",  # deliberately empty page
        "제2장 휴가\n"
        "입사 1년 이상인 직원에게는 매년 15일의 연차휴가가 주어진다. "
        "사용하지 않은 연차는 다음 해로 최대 5일까지 이월할 수 있다. "
        "3일을 초과하는 연속 휴가는 시작일 기준 14일 전까지 신청해야 한다. "
        "병가는 연차와 별도로 연간 10일까지 유급으로 인정되며, 3일 이상 연속 사용 시 진단서를 제출해야 한다.",
        "제3장 출장\n"
        "국내 출장의 숙박비는 1박에 12만 원까지 실비로 지급한다. "
        "출장 중 식비는 하루 3만 원까지 지급하며, 영수증은 출장 종료 후 30일 이내에 제출해야 한다. "
        "해외 출장은 출발 2주 전까지 대표이사의 승인을 받아야 한다.",
    ],
    "보안정책.pdf": [
        "비밀번호와 인증\n"
        "업무 시스템의 비밀번호는 12자 이상이어야 하며, 영문 대소문자, 숫자, 특수문자를 모두 포함해야 한다. "
        "비밀번호는 90일마다 변경해야 하고, 최근에 사용한 3개의 비밀번호는 다시 사용할 수 없다. "
        "관리자 계정에는 2단계 인증이 필수이다.",
        "장비와 반출\n"
        "회사 노트북을 사외로 반출할 때에는 정보보안팀의 사전 승인을 받아야 한다. "
        "노트북을 분실한 경우 24시간 이내에 정보보안팀에 신고해야 한다. "
        "개인 USB 저장장치는 업무용 PC에 연결할 수 없다.",
    ],
    "복리후생.pdf": [
        "건강과 교육\n"
        "모든 직원은 매년 1회 종합건강검진을 회사 비용으로 받을 수 있다. "
        "직무 관련 교육비는 연간 200만 원까지 지원하며, 교육 수료 후 수료증을 제출해야 한다. "
        "사내 동호회에는 1인당 월 2만 원의 활동비를 지원한다.",
        "경조사 지원\n"
        "본인 결혼 시 경조금 100만 원과 5일의 경조휴가를 지급한다. "
        "자녀 출산 시 경조금 50만 원을 지급한다. "
        "부모 사망 시 경조금 100만 원과 5일의 경조휴가를 지급한다.",
    ],
}


def write_pdf(path: Path, pages: list[str]) -> Path:
    """One PDF, one page per text ("" makes an empty page). The font is subset, so a file is small."""
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            left = page.insert_textbox(pymupdf.Rect(60, 60, 535, 780), text, fontfile=str(FONT), fontname="malgun",
                                       fontsize=11, lineheight=1.6)
            if left < 0:
                raise ValueError(f"{path.name}: text does not fit on a page ({left})")
    doc.subset_fonts()
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path, deflate=True, garbage=3)
    return path


def write_pdfs(out: Path) -> list[Path]:
    return [write_pdf(out / name, pages) for name, pages in DOCS.items()]


if __name__ == "__main__":
    for written in write_pdfs(Path(sys.argv[1])):
        print(f"wrote {written}")
