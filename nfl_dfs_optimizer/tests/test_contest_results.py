"""Tests for contest winner recording (accuracy_db.contest_results +
prediction_tracker --record-winner)."""

import argparse

import pytest

import accuracy_db as db
import prediction_tracker as tracker


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', str(tmp_path / 'test.db'))
    db.init_db()
    return db


def seed_contest(temp_db, contest_id=1):
    temp_db.save_contest(contest_id, 2, 'test showdown', 'showdown',
                         ['A @ B'])


class TestSaveContestResult:
    def test_roundtrip(self, temp_db):
        temp_db.save_contest_result(1, 147.32, winning_entry='dkuser')
        result = temp_db.get_contest_result(1)
        assert result['winning_score'] == 147.32
        assert result['winning_entry'] == 'dkuser'
        assert result['recorded_at']

    def test_upsert_overwrites(self, temp_db):
        temp_db.save_contest_result(1, 100.0)
        temp_db.save_contest_result(1, 99.5)
        assert temp_db.get_contest_result(1)['winning_score'] == 99.5

    def test_missing_result_is_none(self, temp_db):
        assert temp_db.get_contest_result(999) is None

    def test_invalid_score_rejected(self, temp_db):
        with pytest.raises(ValueError):
            temp_db.save_contest_result(1, 0)
        with pytest.raises(ValueError):
            temp_db.save_contest_result(1, -5.0)
        with pytest.raises(ValueError):
            temp_db.save_contest_result(1, None)


class TestGameTotals:
    def test_roundtrip_and_upsert(self, temp_db):
        temp_db.save_game_total(1, 43.5, 'implied')
        temp_db.save_game_total(1, 51.0, 'actual')
        assert temp_db.get_game_total(1, 'implied') == 43.5
        assert temp_db.get_game_total(1, 'actual') == 51.0
        # upsert overwrites the same kind, leaves the other alone
        temp_db.save_game_total(1, 48.0, 'actual')
        assert temp_db.get_game_total(1, 'actual') == 48.0
        assert temp_db.get_game_total(1, 'implied') == 43.5

    def test_none_total_is_noop(self, temp_db):
        temp_db.save_game_total(1, None, 'actual')
        assert temp_db.get_game_total(1, 'actual') is None

    def test_missing_is_none(self, temp_db):
        assert temp_db.get_game_total(999, 'implied') is None


class TestRecordWinnerCli:
    def args(self, **kw):
        defaults = {'contest_id': 1, 'winning_score': 120.0,
                    'winning_entry': None}
        defaults.update(kw)
        return argparse.Namespace(**defaults)

    def test_records_for_saved_contest(self, temp_db, capsys):
        seed_contest(temp_db, 1)
        tracker.record_winner(self.args())
        out = capsys.readouterr().out
        assert 'Recorded winner' in out and '120.00' in out
        assert temp_db.get_contest_result(1)['winning_score'] == 120.0

    def test_missing_contest_id(self, temp_db, capsys):
        tracker.record_winner(self.args(contest_id=None))
        assert '--contest-id' in capsys.readouterr().out

    def test_missing_score(self, temp_db, capsys):
        tracker.record_winner(self.args(winning_score=None))
        assert '--winning-score' in capsys.readouterr().out

    def test_unknown_contest_rejected(self, temp_db, capsys):
        # FK-style safety: a contest with no snapshot can't get a result
        tracker.record_winner(self.args(contest_id=4242))
        assert 'not in the DB' in capsys.readouterr().out
        assert temp_db.get_contest_result(4242) is None


class TestSummaryWinnerSection:
    def test_summary_lists_recorded_winners(self, temp_db, capsys):
        seed_contest(temp_db, 1)
        seed_contest(temp_db, 2)
        temp_db.save_contest_result(1, 150.0)
        conn = temp_db.get_connection()
        conn.execute(
            "INSERT INTO lineup_predictions (contest_id, source, mode, "
            "lineup_rank, players_json, total_projected, total_salary, "
            "total_actual) VALUES (1, 'dailyfantasyfuel', 'showdown', 1, "
            "'[]', 100.0, 50000, 140.0)")
        conn.commit()
        conn.close()
        db.display_accuracy_summary()
        out = capsys.readouterr().out
        assert 'VS THE CONTEST WINNER' in out
        assert '140.00' in out and '150.00' in out
        assert '-10.00' in out  # our best - winner
