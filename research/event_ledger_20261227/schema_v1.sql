-- 일별 공시 사건 원장 스키마 v1 (초안) — 정의: ../SPEC_daily_event_ledger_20261227.md §3 · §4
-- 운영에 적용된 것이 아니다. m03_schema_size_sim.py 가 이 파일을 그대로 읽어 잠금 동작과 용량을 시험한다.
-- 표 + 색인 + 잠금(맨 아래)까지가 한 벌이다. 잠금 없이 표만 만들면 덧붙이기 전용이 아니다.

-- ① 원장: 공시(접수번호) × 상장 회사(CIK) 한 쌍에 한 행. 덧붙이기만.
CREATE TABLE IF NOT EXISTS event_ledger (
    accession_no  TEXT    NOT NULL,             -- 접수번호 '0001140361-26-049485' (중복 방지 키)
    cik           INTEGER NOT NULL CHECK (typeof(cik)='integer'),   -- 이 공시가 실린 상장 회사(Form 4 는 발행사가 아닐 수 있다 → form4_filing.issuer_cik)
    event_type    TEXT    NOT NULL CHECK (event_type IN ('F4','F5','8K','OFFER','SHELF','LATE','OTHER')),
    form          TEXT    NOT NULL,             -- 원래 양식명 '4' '4/A' '8-K' '424B5' 'NT 10-Q'
    tickers       TEXT,                         -- 처음 본 날의 cik_ticker 매핑 중 그 회사의 가장 최근 갱신분만(쉼표로 이음) — 고치지 않는다
    ticker_map_date TEXT,                       -- 그 매핑이 갱신된 날(주 1회라 최대 7일 묵을 수 있다)
    filing_date   TEXT    NOT NULL CHECK (filing_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),   -- SEC 가 붙인 접수일
    accepted_at   TEXT,                         -- SEC 가 준 접수 시각 원문 '2026-12-23T23:31:00.000Z'(UTC. 틀릴 수 있다 — SPEC §2)
    item_codes    TEXT,                         -- 8-K 항목 '2.02,9.01' · 다른 양식은 ''
    report_date   TEXT,                         -- 보고 대상일(있으면)
    primary_doc   TEXT,                         -- 본문 파일 경로 'xslF345X06/form4.xml'
    size_bytes    INTEGER,                      -- 제출 전체 크기
    first_seen_at TEXT    NOT NULL CHECK (first_seen_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),   -- 우리가 처음 본 실제 시각(UTC)
    seen_mode     TEXT    NOT NULL CHECK (seen_mode IN ('baseline','live','lagged','backfill')),
    run_id        TEXT    NOT NULL,             -- ledger_run 과 잇는다
    source_url    TEXT GENERATED ALWAYS AS (    -- 저장하지 않고 계산(용량 0)
        'https://www.sec.gov/Archives/edgar/data/' || cik || '/' || replace(accession_no,'-','') || '/' || coalesce(primary_doc,'')) VIRTUAL,
    PRIMARY KEY (accession_no, cik)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_ledger_cik_date  ON event_ledger(cik, filing_date);
CREATE INDEX IF NOT EXISTS ix_ledger_type_date ON event_ledger(event_type, filing_date);

-- 이력을 처음 읽은 회사 목록 — '새로 매핑된 회사의 지난 공시'와 '알던 회사의 늦게 나타난 공시'를 가른다
CREATE TABLE IF NOT EXISTS ledger_cik (
    cik INTEGER PRIMARY KEY, first_read_at TEXT NOT NULL CHECK (first_read_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'), run_id TEXT NOT NULL
) WITHOUT ROWID;

-- ② Form 4 · 5 원문에서 뽑은 것(공시 1건 = 1행). 덧붙이기만.
CREATE TABLE IF NOT EXISTS form4_filing (
    accession_no TEXT PRIMARY KEY NOT NULL,
    issuer_cik INTEGER NOT NULL, issuer_symbol TEXT,
    doc_type TEXT, period_of_report TEXT, orig_filed TEXT,      -- orig_filed = 정정(4/A)이 가리키는 원 제출일
    not_sec16 INTEGER, aff10b5one INTEGER,                      -- 10b5-1(예약 매매) 표시. 칸이 없으면 NULL
    n_owners INTEGER, codes TEXT,                               -- codes = 비파생 거래 코드별 건수 'A1,F1,P2'
    fetched_at TEXT NOT NULL CHECK (fetched_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'), parser_ver TEXT NOT NULL, run_id TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS form4_owner (
    accession_no TEXT NOT NULL, owner_cik INTEGER NOT NULL,
    is_director INTEGER, is_officer INTEGER, is_tenpct INTEGER, is_other INTEGER, officer_title TEXT,
    PRIMARY KEY (accession_no, owner_cik)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS form4_tx (                           -- 비파생 거래 중 P · S 만(insider_tx 와 같은 범위)
    accession_no TEXT NOT NULL, seq INTEGER NOT NULL,           -- seq = XML 안의 순서
    trans_date TEXT, code TEXT, acq_disp TEXT, shares REAL, price REAL, shares_after REAL,
    direct_indirect TEXT, security_title TEXT,
    PRIMARY KEY (accession_no, seq)
) WITHOUT ROWID;

-- ③ 본문 발췌 · 요약 · LLM 센서 결과가 들어갈 자리. 원장 행은 고칠 수 없으므로 따로 덧붙인다(지금은 0행).
CREATE TABLE IF NOT EXISTS event_text (
    accession_no TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('raw_snippet','summary','sensor')),
    producer TEXT NOT NULL, producer_ver TEXT NOT NULL,         -- 예: 'rule' / 'claude-haiku-5-5' · 프롬프트 해시 + 스키마 버전
    source_doc TEXT NOT NULL, part TEXT NOT NULL DEFAULT '',    -- 어느 파일의 어느 부분인가(항목 코드 · 순번)
    content TEXT NOT NULL, meta TEXT,                           -- meta(JSON): 원문 해시 · 인용 대조 결과 · 토큰 수 · 모델 지식 마감일
    created_at TEXT NOT NULL CHECK (created_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'), run_id TEXT NOT NULL,
    PRIMARY KEY (accession_no, kind, producer, producer_ver, source_doc, part)
) WITHOUT ROWID;

-- ④ 실행 기록. ledger_run 은 목록과 같은 트랜잭션에서 넣는다. 원문 단계의 결과는 ledger_run_step 에 따로 덧붙인다.
CREATE TABLE IF NOT EXISTS ledger_run (
    run_id TEXT PRIMARY KEY NOT NULL,                           -- 실행 시작 시각 UTC '20261229T084700Z'(거래일이 아니다 — 같은 날 두 번 돌 수 있다)
    session_date TEXT, listed_at TEXT NOT NULL CHECK (listed_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'),                 -- 그 실행의 거래일 · 목록을 커밋한 시각
    status TEXT NOT NULL CHECK (status IN ('ok','edgar_closed','stale_source','form_missing')),
    zip_built_at TEXT, zip_bytes INTEGER, ciks_known INTEGER, ciks_read INTEGER,
    max_filing_date TEXT, settled_date TEXT NOT NULL CHECK (settled_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),   -- settled_date = 이 실행까지 다 올라왔다고 보는 마지막 접수일(SPEC §2-2)
    n_new TEXT, n_seen INTEGER, n_old_skipped INTEGER, note TEXT
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ledger_run_step (
    run_id TEXT NOT NULL, step TEXT NOT NULL,                   -- 'form4_xml' · 'check_weekly' · 'check_index'
    finished_at TEXT NOT NULL CHECK (finished_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'), done INTEGER, left_cnt INTEGER, failed INTEGER, note TEXT,
    PRIMARY KEY (run_id, step)
) WITHOUT ROWID;
-- SEC 쪽 값이 바뀌거나 사라진 것을 본 기록. 원장은 그대로 둔다.
CREATE TABLE IF NOT EXISTS ledger_change (
    accession_no TEXT NOT NULL, cik INTEGER NOT NULL, field TEXT NOT NULL,   -- 바뀐 칸 이름 또는 'vanished' · 'reappeared'
    old_value TEXT, new_value TEXT, seen_at TEXT NOT NULL CHECK (seen_at GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z'), run_id TEXT NOT NULL,
    PRIMARY KEY (accession_no, cik, field, seen_at)
) WITHOUT ROWID;

-- ⑤ 상태표(고쳐 쓰는 유일한 표) — 원문을 아직 못 받은 것. 잠금이 없어 같은 키를 넣으면 오류다 → 코드가 접수번호로 중복을 없앤 뒤 넣는다
CREATE TABLE IF NOT EXISTS fetch_queue (
    accession_no TEXT NOT NULL, kind TEXT NOT NULL,             -- 'form4_xml' (뒤에 '8k_text')
    cik INTEGER NOT NULL, primary_doc TEXT, queued_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, last_try_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','failed')),   -- 끝난 것은 행을 지운다
    PRIMARY KEY (accession_no, kind)
) WITHOUT ROWID;

-- ⑥ 잠금: 고치기 · 지우기는 오류, 같은 키를 다시 넣는 것은 조용히 무시(INSERT OR REPLACE 로 덮는 것까지 막는다)
CREATE TRIGGER IF NOT EXISTS event_ledger_no_update BEFORE UPDATE ON event_ledger BEGIN SELECT RAISE(ABORT,'append-only: event_ledger'); END;
CREATE TRIGGER IF NOT EXISTS event_ledger_no_delete BEFORE DELETE ON event_ledger BEGIN SELECT RAISE(ABORT,'append-only: event_ledger'); END;
CREATE TRIGGER IF NOT EXISTS event_ledger_no_replace BEFORE INSERT ON event_ledger WHEN EXISTS (SELECT 1 FROM event_ledger WHERE accession_no=NEW.accession_no AND cik=NEW.cik) BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS ledger_cik_no_update BEFORE UPDATE ON ledger_cik BEGIN SELECT RAISE(ABORT,'append-only: ledger_cik'); END;
CREATE TRIGGER IF NOT EXISTS ledger_cik_no_delete BEFORE DELETE ON ledger_cik BEGIN SELECT RAISE(ABORT,'append-only: ledger_cik'); END;
CREATE TRIGGER IF NOT EXISTS ledger_cik_no_replace BEFORE INSERT ON ledger_cik WHEN EXISTS (SELECT 1 FROM ledger_cik WHERE cik=NEW.cik) BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS form4_filing_no_update BEFORE UPDATE ON form4_filing BEGIN SELECT RAISE(ABORT,'append-only: form4_filing'); END;
CREATE TRIGGER IF NOT EXISTS form4_filing_no_delete BEFORE DELETE ON form4_filing BEGIN SELECT RAISE(ABORT,'append-only: form4_filing'); END;
CREATE TRIGGER IF NOT EXISTS form4_filing_no_replace BEFORE INSERT ON form4_filing WHEN EXISTS (SELECT 1 FROM form4_filing WHERE accession_no=NEW.accession_no) BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS form4_owner_no_update BEFORE UPDATE ON form4_owner BEGIN SELECT RAISE(ABORT,'append-only: form4_owner'); END;
CREATE TRIGGER IF NOT EXISTS form4_owner_no_delete BEFORE DELETE ON form4_owner BEGIN SELECT RAISE(ABORT,'append-only: form4_owner'); END;
CREATE TRIGGER IF NOT EXISTS form4_owner_no_replace BEFORE INSERT ON form4_owner WHEN EXISTS (SELECT 1 FROM form4_owner WHERE accession_no=NEW.accession_no AND owner_cik=NEW.owner_cik) BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS form4_tx_no_update BEFORE UPDATE ON form4_tx BEGIN SELECT RAISE(ABORT,'append-only: form4_tx'); END;
CREATE TRIGGER IF NOT EXISTS form4_tx_no_delete BEFORE DELETE ON form4_tx BEGIN SELECT RAISE(ABORT,'append-only: form4_tx'); END;
CREATE TRIGGER IF NOT EXISTS form4_tx_no_replace BEFORE INSERT ON form4_tx WHEN EXISTS (SELECT 1 FROM form4_tx WHERE accession_no=NEW.accession_no AND seq=NEW.seq) BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS event_text_no_update BEFORE UPDATE ON event_text BEGIN SELECT RAISE(ABORT,'append-only: event_text'); END;
CREATE TRIGGER IF NOT EXISTS event_text_no_delete BEFORE DELETE ON event_text BEGIN SELECT RAISE(ABORT,'append-only: event_text'); END;
CREATE TRIGGER IF NOT EXISTS event_text_no_replace BEFORE INSERT ON event_text WHEN EXISTS (SELECT 1 FROM event_text WHERE accession_no=NEW.accession_no AND kind=NEW.kind AND producer=NEW.producer AND producer_ver=NEW.producer_ver AND source_doc=NEW.source_doc AND part=NEW.part) BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS ledger_run_no_update BEFORE UPDATE ON ledger_run BEGIN SELECT RAISE(ABORT,'append-only: ledger_run'); END;
CREATE TRIGGER IF NOT EXISTS ledger_run_no_delete BEFORE DELETE ON ledger_run BEGIN SELECT RAISE(ABORT,'append-only: ledger_run'); END;
CREATE TRIGGER IF NOT EXISTS ledger_run_no_replace BEFORE INSERT ON ledger_run WHEN EXISTS (SELECT 1 FROM ledger_run WHERE run_id=NEW.run_id) BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS ledger_run_step_no_update BEFORE UPDATE ON ledger_run_step BEGIN SELECT RAISE(ABORT,'append-only: ledger_run_step'); END;
CREATE TRIGGER IF NOT EXISTS ledger_run_step_no_delete BEFORE DELETE ON ledger_run_step BEGIN SELECT RAISE(ABORT,'append-only: ledger_run_step'); END;
CREATE TRIGGER IF NOT EXISTS ledger_run_step_no_replace BEFORE INSERT ON ledger_run_step WHEN EXISTS (SELECT 1 FROM ledger_run_step WHERE run_id=NEW.run_id AND step=NEW.step) BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS ledger_change_no_update BEFORE UPDATE ON ledger_change BEGIN SELECT RAISE(ABORT,'append-only: ledger_change'); END;
CREATE TRIGGER IF NOT EXISTS ledger_change_no_delete BEFORE DELETE ON ledger_change BEGIN SELECT RAISE(ABORT,'append-only: ledger_change'); END;
CREATE TRIGGER IF NOT EXISTS ledger_change_no_replace BEFORE INSERT ON ledger_change WHEN EXISTS (SELECT 1 FROM ledger_change WHERE accession_no=NEW.accession_no AND cik=NEW.cik AND field=NEW.field AND seen_at=NEW.seen_at) BEGIN SELECT RAISE(IGNORE); END;
