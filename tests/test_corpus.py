"""Parsing, chunking and tokenizing: page numbers that do not shift, ids that repeat, words that stay apart."""

import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest
import synthetic
from conftest import read_jsonl

from labkit_ko.chunking import chunk_pages
from labkit_ko.pdfparse import parse_folder, parse_pdf
from labkit_ko.tokenizers import _kiwi, get_tokenizer, tokenize_ko_kiwi, tokenize_space

DATA = Path(__file__).parent / "data"


def test_an_empty_page_is_kept_so_later_pages_keep_their_numbers(synthetic_raw):
    pages = parse_pdf(synthetic_raw / "취업규칙.pdf")
    assert [p["page"] for p in pages] == [1, 2, 3, 4]
    assert pages[1]["text"] == ""
    assert pages[2]["text"].startswith("제2장 휴가")


def test_the_synthetic_pdfs_still_extract_to_the_recorded_pages(synthetic_raw):
    # tests/data/pages.jsonl (and the golden set's quotes) were made from these PDFs
    assert parse_folder(synthetic_raw) == read_jsonl(DATA / "pages.jsonl")


def test_the_file_name_is_the_nfc_basename_even_when_the_file_is_named_in_nfd(tmp_path, synthetic_raw):
    nfd = unicodedata.normalize("NFD", "보안정책.pdf")
    shutil.copy(synthetic_raw / "보안정책.pdf", tmp_path / nfd)
    pages = parse_folder(tmp_path)
    assert {p["file"] for p in pages} == {unicodedata.normalize("NFC", "보안정책.pdf")}


PAGES = [{"file": "a.pdf", "page": 1, "text": "첫 문장이다. 둘째 문장이다.\n셋째 문장은 줄이\n바뀐다."},
         {"file": "a.pdf", "page": 2, "text": ""},
         {"file": "a.pdf", "page": 3, "text": "넷째 문장이다."}]


def test_chunk_ids_are_the_same_on_every_run_and_name_file_page_and_position():
    one, two = chunk_pages(PAGES, 12), chunk_pages(PAGES, 12)
    assert one == two
    # the third sentence (14 chars) is longer than 12, so it is cut at its line break into two chunks
    assert [c["chunk_id"] for c in one] == ["a.pdf#p1#c0", "a.pdf#p1#c1", "a.pdf#p1#c2", "a.pdf#p1#c3", "a.pdf#p3#c0"]
    assert [c["content"] for c in one][2:4] == ["셋째 문장은 줄이", "바뀐다."]


def test_chunks_stay_on_their_page_and_line_wraps_become_spaces():
    chunks = chunk_pages(PAGES, 1000)
    assert [(c["page"], c["content"]) for c in chunks] == [
        (1, "첫 문장이다. 둘째 문장이다. 셋째 문장은 줄이 바뀐다."), (3, "넷째 문장이다.")]


def test_a_sentence_that_fits_is_never_cut():
    text = "가나다라마바사 아자차카타파하이다. 둘째 문장이다."
    chunks = chunk_pages([{"file": "a.pdf", "page": 1, "text": text}], 24)
    assert [c["content"] for c in chunks] == ["가나다라마바사 아자차카타파하이다.", "둘째 문장이다."]


def test_a_page_without_sentence_ends_is_still_cut_to_max_chars():
    # A table or a list has no '.', so the old splitter made one chunk of the whole page (3,467 chars in review).
    table = "\n".join(f"항목{i} 연차 {i}일 병가 {i % 7}일" for i in range(200))
    chunks = chunk_pages([{"file": "t.pdf", "page": 1, "text": table}], 80)
    assert len(chunks) > 1 and max(len(c["content"]) for c in chunks) <= 80
    assert " ".join(c["content"] for c in chunks).split() == table.split()  # nothing lost, nothing reordered


def test_an_oversize_sentence_is_split_at_its_line_breaks_before_its_spaces():
    rows = "이름 홍길동 부서 인사팀\n이름 김철수 부서 총무팀\n이름 이영희 부서 재무팀"
    chunks = chunk_pages([{"file": "t.pdf", "page": 1, "text": rows}], 20)  # a row is 13 chars, two do not fit
    assert [c["content"] for c in chunks] == ["이름 홍길동 부서 인사팀", "이름 김철수 부서 총무팀", "이름 이영희 부서 재무팀"]


def test_a_line_longer_than_max_chars_is_wrapped_at_spaces_and_a_longer_word_is_cut():
    chunks = chunk_pages([{"file": "t.pdf", "page": 1, "text": "하나 둘 셋 넷 다섯 여섯 " + "가" * 25}], 10)
    assert all(len(c["content"]) <= 10 for c in chunks)
    assert "".join(c["content"] for c in chunks).replace(" ", "") == "하나둘셋넷다섯여섯" + "가" * 25


def test_a_korean_sentence_end_without_a_space_still_ends_the_sentence():
    chunks = chunk_pages([{"file": "a.pdf", "page": 1, "text": "첫째 문장이다.둘째 문장이다. 금리는 1.5배이다."}], 12)
    assert [c["content"] for c in chunks] == ["첫째 문장이다.", "둘째 문장이다.", "금리는 1.5배이다."]


def test_page_text_is_nfc_even_when_the_pdf_holds_decomposed_hangul(tmp_path):
    nfd = unicodedata.normalize("NFD", "비밀번호는 12자 이상이어야 한다.")
    synthetic.write_pdf(tmp_path / "nfd.pdf", [nfd])
    text = parse_pdf(tmp_path / "nfd.pdf")[0]["text"]
    assert text == unicodedata.normalize("NFC", text) and "비밀번호" in text


def test_kiwi_tokens_are_the_same_for_nfd_and_nfc_text():
    nfc = "업무 시스템의 비밀번호는 12자 이상이어야 한다"
    assert tokenize_ko_kiwi([unicodedata.normalize("NFD", nfc)]) == tokenize_ko_kiwi([nfc])
    assert tokenize_space([unicodedata.normalize("NFD", nfc)]) == tokenize_space([nfc])


def test_pdfs_in_subfolders_are_read_and_a_repeated_file_name_is_refused(tmp_path, synthetic_raw):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    shutil.copy(synthetic_raw / "보안정책.pdf", tmp_path / "a" / "보안정책.pdf")
    assert {p["file"] for p in parse_folder(tmp_path)} == {"보안정책.pdf"}
    shutil.copy(synthetic_raw / "보안정책.pdf", tmp_path / "b" / "보안정책.pdf")
    with pytest.raises(ValueError, match="보안정책.pdf"):
        parse_folder(tmp_path)  # labkit names a document by its file name only


def test_the_report_names_empty_pages_per_file_and_files_that_were_skipped(tmp_path, synthetic_raw):
    from labkit_ko.pdfparse import folder_report

    shutil.copy(synthetic_raw / "취업규칙.pdf", tmp_path / "취업규칙.pdf")
    (tmp_path / "메모.docx").write_bytes(b"not a pdf")
    pages = parse_folder(tmp_path)
    lines = folder_report(tmp_path, pages)
    assert any("취업규칙.pdf" in line and "2" in line and "empty" in line for line in lines)
    assert any("메모.docx" in line and "skipped" in line for line in lines)


def test_max_chars_below_one_is_refused():
    with pytest.raises(ValueError):
        chunk_pages(PAGES, 0)


def test_space_tokenizer_keeps_words_apart_around_punctuation():
    # AutoRAG's space tokenizer turned 이내(약관 제5조) into 이내약관 제5조.
    assert tokenize_space(["보험금 청구는 3년 이내(약관 제5조)에 한다."]) == [
        ["보험금", "청구는", "3년", "이내", "약관", "제5조", "에", "한다"]]


def test_kiwi_splits_particles_and_keeps_repeats():
    tokens = tokenize_ko_kiwi(["연차는 연차를 쓴다"])[0]
    assert tokens.count("연차") == 2  # term frequency kept (AutoRAG's porter_stemmer returned a set)
    assert "는" in tokens and "를" in tokens


THREADS_MAKE_KIWI = """
import sys
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, sys.argv[1])
import labkit_ko.tokenizers as tk
with ThreadPoolExecutor(4) as pool:
    made = list(pool.map(lambda _: tk._kiwi(), range(4)))
print(len({id(m) for m in made}))
"""


def test_threads_that_start_together_in_a_new_process_share_one_kiwi():
    # The race needs a fresh process: kiwipiepy imported and Kiwi built inside the threads, as in labkit's first
    # batch. An unlocked lru_cache gave 4 instances there; in this test process kiwi is already loaded and it gave 1.
    src = Path(__file__).resolve().parents[1] / "src"
    out = subprocess.run([sys.executable, "-I", "-c", THREADS_MAKE_KIWI, str(src)], capture_output=True, text=True,
                         timeout=300)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "1"


def test_one_kiwi_instance_is_reused():
    tokenize_ko_kiwi(["가"])
    first = _kiwi()
    tokenize_ko_kiwi(["나"])
    assert _kiwi() is first


def test_an_unknown_tokenizer_is_refused():
    with pytest.raises(ValueError, match="unknown"):
        get_tokenizer("porter_stemmer")


def test_content_tokens_drop_a_questions_form_and_keep_its_topic():
    from labkit_ko.tokenizers import tokenize_ko_kiwi_content
    q, page = tokenize_ko_kiwi_content(["주택연금은 몇 살부터 가입할 수 있어요?",
                                        "주택연금 가입자격은 주택소유자 또는 배우자가 55세 이상으로"])
    assert q == ["주택", "연금", "살", "가입"]
    assert {"주택", "연금", "가입", "55", "세"} <= set(page) and not {"은", "가", "으로"} & set(page)
    (form,) = tokenize_ko_kiwi_content(["신용거래 담보비율이 부족하면 어떻게 되나요?"])
    assert form == ["신용", "거래", "담보", "비율", "부족"]  # 어떻 (VA-I), 되, 나요 dropped
    (trade,) = tokenize_ko_kiwi_content(["증권사가 제 주문 없이 주식을 사고팔 수 있어요?"])
    assert {"증권사", "주문", "주식"} <= set(trade) and not {"수", "있", "어요", "가", "을", "제"} & set(trade)


def test_the_content_tokenizer_is_chosen_by_name_and_records_kiwi_versions():
    from labkit_ko import index
    from labkit_ko.tokenizers import tokenize_ko_kiwi_content
    assert get_tokenizer("ko_kiwi_content") is tokenize_ko_kiwi_content
    assert set(index.tokenizer_packages("ko_kiwi_content")) == {"kiwipiepy", "kiwipiepy-model"}


def test_content_tokens_keep_irregular_verb_and_adjective_stems():
    from labkit_ko.tokenizers import tokenize_ko_kiwi_content
    # kiwi tags them VA-I, VV-R: the base tag decides, so 가깝 and 받 stay
    assert tokenize_ko_kiwi_content(["가까운 지점에서 이자를 더 받나요?"])[0] == ["가깝", "지점", "이자", "받"]
