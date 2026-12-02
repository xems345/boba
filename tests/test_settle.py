import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from settle import settle_market, settle_leg, settle_acca
from stats import channel_stats, format_channel

def m(t, side=None, line=None, period=None):
    return {"type": t, "side": side, "line": line, "period": period}

class SettleTests(unittest.TestCase):
    def test_1x2_dc_dnb_btts(self):
        self.assertEqual(settle_market(m("1x2", "home"), 2, 1)[0], "win")
        self.assertEqual(settle_market(m("1x2", "draw"), 2, 1)[0], "loss")
        self.assertEqual(settle_market(m("dc", "X2"), 1, 1)[0], "win")
        self.assertEqual(settle_market(m("dnb", "home"), 0, 0)[0], "push")
        self.assertEqual(settle_market(m("btts", "no"), 1, 0)[0], "win")

    def test_double_chance_code_outcomes(self):
        self.assertEqual(settle_market(m("dc", "1X"), 2, 1)[0], "win")
        self.assertEqual(settle_market(m("dc", "1X"), 1, 2)[0], "loss")
        self.assertEqual(settle_market(m("dc", "X2"), 2, 2)[0], "win")
        self.assertEqual(settle_market(m("dc", "2X"), 1, 2)[0], "win")
        self.assertEqual(settle_market(m("dc", "12"), 1, 1)[0], "loss")
        self.assertEqual(settle_market(m("dc", "12"), 2, 1)[0], "win")
        self.assertEqual(settle_market(m("dc", None), 1, 1)[0], "unknown")

    def test_draw_no_bet_final_scores_and_swapped_teams(self):
        self.assertEqual(settle_market(m("dnb", "away"), 1, 2)[0], "win")
        self.assertEqual(settle_market(m("dnb", "away"), 2, 1)[0], "loss")
        self.assertEqual(settle_market(m("dnb", None), 2, 1)[0], "unknown")
        leg = {"market": m("dc", "X2")}
        self.assertEqual(settle_leg(leg, "football", {"home_score": 2, "away_score": 2, "swapped": True})[0], "win")
        self.assertEqual(settle_leg(leg, "football", {"home_score": 2, "away_score": 0, "swapped": True})[0], "win")
        dnb_leg = {"market": m("dnb", "away")}
        self.assertEqual(settle_leg(dnb_leg, "football", {"home_score": 2, "away_score": 0, "swapped": True})[0], "win")

    def test_totals_including_quarter_lines(self):
        self.assertEqual(settle_market(m("total", "over", 2.5), 2, 1)[0], "win")
        self.assertEqual(settle_market(m("total", "under", 3.0), 2, 1)[0], "push")
        self.assertEqual(settle_market(m("total", "over", 2.25), 1, 1)[0], "half_loss")
        self.assertEqual(settle_market(m("total", "over", 2.75), 2, 1)[0], "half_win")

    def test_handicaps(self):
        self.assertEqual(settle_market(m("handicap", "home", -1.5), 2, 1)[0], "loss")
        self.assertEqual(settle_market(m("handicap", "away", 1.5), 2, 1)[0], "win")
        self.assertEqual(settle_market(m("handicap", "home", -0.75), 1, 0)[0], "half_win")
        self.assertEqual(settle_market(m("handicap", "home", -0.25), 0, 0)[0], "half_loss")

    def test_unsupported_stays_unknown(self):
        self.assertEqual(settle_market(m("total", "over", 0.5, "1st half"), 1, 0)[0], "unknown")
        self.assertEqual(settle_market(m("team_total"), 1, 0)[0], "unknown")
        self.assertEqual(settle_market(m("handicap_eu", "home", -1), 1, 0)[0], "unknown")

    def test_leg_rules(self):
        leg = {"market": m("1x2", "home")}
        self.assertEqual(settle_leg(leg, "football", {"home_score": 1, "away_score": 2, "swapped": True})[0], "win")
        self.assertEqual(settle_leg(leg, "football", {"home_score": 2, "away_score": 1, "extra_time": True})[0], "unknown")
        self.assertEqual(settle_leg(leg, "basketball", {"home_score": 101, "away_score": 99, "extra_time": True})[0], "win")
        self.assertEqual(settle_leg(leg, "football", {"void": True})[0], "void")
        self.assertEqual(settle_leg(leg, "tennis", {"home_score": 2, "away_score": 0})[0], "unknown")

    def test_acca(self):
        self.assertEqual(settle_acca(["win", "win"], [1.5, 1.7])[0], "win")
        self.assertEqual(settle_acca(["win", "loss"], [1.5, 1.7])[0], "loss")
        self.assertEqual(settle_acca(["win", "void"], [1.5, 1.7])[0], "win")
        self.assertEqual(settle_acca(["void", "push"], [1.5, 1.7])[0], "push")
        self.assertEqual(settle_acca(["win", "unknown"], [1.5, 1.7])[0], "unknown")
        self.assertEqual(settle_acca(["half_loss", "win"], [1.9, 1.5])[0], "loss")
        self.assertEqual(settle_acca(["half_loss", "win"], [1.9, 2.5])[0], "win")

class StatsTests(unittest.TestCase):
    def test_win_rate_excludes_void_push_pending_unknown(self):
        rows = [{"channel_name": "A", "outcome": o} for o in
                ["win", "win", "win", "loss", "void", "push", "pending", "unknown", "half_win", "half_loss"]]
        s = channel_stats(rows, ["A", "B"])
        a = s["A"]
        self.assertEqual(a["total"], 10); self.assertEqual(a["wins"], 3.5); self.assertEqual(a["losses"], 1.5)
        self.assertEqual(a["win_rate"], 70.0)
        self.assertIsNone(s["B"]["win_rate"]); self.assertEqual(s["B"]["total"], 0)
        self.assertIn("70.0%", format_channel("A", a))

if __name__ == "__main__":
    unittest.main()
