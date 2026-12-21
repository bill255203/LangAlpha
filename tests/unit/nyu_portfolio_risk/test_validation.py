"""CSV validation: every problem reported, by line, before anything is priced."""

from __future__ import annotations

from datetime import date

import pytest

from tests.unit.nyu_portfolio_risk.conftest import EXAMPLES

TODAY = date(2026, 12, 21)
HEADER = (
    "symbol,instrument_type,quantity,strike,expiry,right,underlying,multiplier,"
    "strategy,theme,proxy,mark_price,currency,notes"
)


def _write(tmp_path, name, *rows, header=HEADER):
    path = tmp_path / f"{name}.csv"
    path.write_text("\n".join([header, *rows]) + "\n")
    return path


def test_examples_validate(rf):
    books = rf.load_portfolios(EXAMPLES, today=TODAY)
    assert set(books) == {"pm_equity", "pm_macro"}
    for positions in books.values():
        assert 20 <= len(positions) <= 30
        types = {p.instrument_type for p in positions}
        assert {"option", "future", "bond", "cash"} <= types
        assert any(p.quantity < 0 for p in positions), "examples include shorts"
        assert any(p.instrument_type == "bond" and p.proxy for p in positions)
        for p in positions:
            if p.instrument_type == "option":
                assert p.expiry > TODAY and p.multiplier == 100


def test_missing_column_names_the_column(rf, tmp_path):
    path = _write(tmp_path, "book", "AAPL,equity,10", header="symbol,instrument_type,quantity")
    with pytest.raises(rf.PortfolioValidationError, match="missing column.*strike"):
        rf.load_portfolio_csv(path, today=TODAY)


def test_every_problem_is_reported_with_its_line(rf, tmp_path):
    path = _write(
        tmp_path,
        "book",
        "AAPL,equity,abc,,,,,,,,,,USD,",  # line 2: quantity
        "XYZ,swap,10,,,,,,,,,,USD,",  # line 3: type
        "NVDA 145C,option,1,145,2026-01-16,C,NVDA,100,,,,,USD,",  # line 4: expired
        "SPY P,option,1,,2027-03-19,X,,100,,,,,USD,",  # line 5: strike, right, underlying
        "ES=F,future,1,,,,,,,,,,USD,",  # line 6: multiplier
        "CORP BOND,bond,100000,,,,,0.01,,,,,USD,",  # line 7: proxy or mark
        "MSFT,equity,0,,,,,,,,,,USD,",  # line 8: zero
        "TSLA,equity,5,100,,,,,,,,,USD,",  # line 9: option field on a stock
    )
    with pytest.raises(rf.PortfolioValidationError) as err:
        rf.load_portfolio_csv(path, today=TODAY)
    text = str(err.value)
    for needle in (
        "line 2 (AAPL): a numeric column",
        "line 3 (XYZ): instrument_type 'swap'",
        "line 4 (NVDA 145C): option expiry 2026-01-16 is not in the future",
        "line 5 (SPY P): option needs a positive strike",
        "line 5 (SPY P): option right 'X'",
        "line 5 (SPY P): option needs an underlying",
        "line 6 (ES=F): future needs its contract multiplier",
        "line 7 (CORP BOND): bond needs a proxy",
        "line 8 (MSFT): quantity must be a non-zero",
        "line 9 (TSLA): strike/expiry/right are for options only",
    ):
        assert needle in text, needle


def test_reserved_and_bad_names(rf, tmp_path):
    with pytest.raises(rf.PortfolioValidationError, match="reserved"):
        rf.load_portfolio_csv(_write(tmp_path, "total", "AAPL,equity,1,,,,,,,,,,USD,"), today=TODAY)
    with pytest.raises(rf.PortfolioValidationError, match="file name"):
        rf.parse_positions([{"symbol": "AAPL", "instrument_type": "equity", "quantity": "1"}], "My Book")


def test_duplicates_are_refused(rf, tmp_path):
    path = _write(tmp_path, "book", "AAPL,equity,1,,,,,,,,,,USD,", "aapl,equity,2,,,,,,,,,,USD,")
    with pytest.raises(rf.PortfolioValidationError, match="duplicate position AAPL"):
        rf.load_portfolio_csv(path, today=TODAY)


def test_option_defaults_and_cash(rf, tmp_path):
    path = _write(
        tmp_path,
        "book",
        "NVDA 2027-03-19 145C,option,-2,145,2027-03-19,call,nvda,,,,,,USD,",
        "USD CASH,cash,1000,,,,,,,,,,USD,",
    )
    opt, cash = rf.load_portfolio_csv(path, today=TODAY)
    assert (opt.right, opt.underlying, opt.multiplier, opt.price_symbol) == ("C", "NVDA", 100.0, "NVDA")
    assert opt.key == "NVDA 2027-03-19 145C"
    assert cash.mark_price == 1.0 and cash.price_symbol is None


def test_folder_validates_all_files_together(rf, tmp_path):
    _write(tmp_path, "a", "AAPL,equity,0,,,,,,,,,,USD,")
    _write(tmp_path, "b", "XYZ,swap,1,,,,,,,,,,USD,")
    with pytest.raises(rf.PortfolioValidationError) as err:
        rf.load_portfolios(tmp_path, today=TODAY)
    assert "a.csv" in str(err.value) and "b.csv" in str(err.value)


def test_portfolio_folder_prefers_the_drive(rf, tmp_path, monkeypatch):
    monkeypatch.delenv("NYU_PORTFOLIO_DIR", raising=False)
    drive = tmp_path / ".agents/drive/personal/portfolios"
    local = tmp_path / "portfolios"
    local.mkdir(parents=True)
    _write(local, "x", "AAPL,equity,1,,,,,,,,,,USD,")
    assert rf.find_portfolio_folder(tmp_path) == local
    drive.mkdir(parents=True)
    _write(drive, "y", "AAPL,equity,1,,,,,,,,,,USD,")
    assert rf.find_portfolio_folder(tmp_path) == drive
    with pytest.raises(rf.PortfolioValidationError, match="no portfolio CSVs"):
        rf.find_portfolio_folder(tmp_path / "empty")
