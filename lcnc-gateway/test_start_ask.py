"""The start question's pure rules (start_ask.py; start message plans v2 + v3,
Codex R502–R504): the claim, the reason to ask, the offers, the redemption
ONCE into a proof, the proof at every point, the ask book."""
import unittest

import start_ask as sa


def sit(verified=True, version=10, start_line=0, action="start", program="E.1", why=None):
    return sa.Situation(verified=verified, why=why if not verified else None, program_id=program,
                        pub_program=program, pub_version=version, action=action, start_line=start_line)


RUNNING = sa.Claim(10, "running", None)
ENDED_CLEAR = sa.Claim(10, "ended", "full-clear")
ENDED_RESTRICTED = sa.Claim(10, "ended", "restricted")
NOT_CHECKED = sa.Claim(10, "not_checked", None)
NONE = sa.Claim(None, "none", None)
DIGEST = sa.job_digest("start", 0)


class TestClaim(unittest.TestCase):
    def test_absent_is_an_old_client_and_malformed_asks(self):
        self.assertIsNone(sa.parse_claim(None))
        self.assertEqual(sa.parse_claim("x").calc, "running")
        self.assertEqual(sa.parse_claim({"calc": "weird"}).calc, "running")
        self.assertEqual(sa.parse_claim({"calc": "ended"}).calc, "running", "an ended claim without a result")
        self.assertEqual(sa.parse_claim({"calc": "ended", "result": "restricted", "version": 3}),
                         sa.Claim(3, "ended", "restricted"))
        self.assertIsNone(sa.parse_claim({"calc": "running", "version": True}).version, "a bool is no version")


class TestReason(unittest.TestCase):
    def test_each_reason(self):
        self.assertEqual(sa.consent_reason(sit(start_line=7), ENDED_CLEAR), "run_from_line")
        self.assertEqual(sa.consent_reason(sit(verified=False, why="no publication of this program"), ENDED_CLEAR),
                         "unverified")
        self.assertEqual(sa.consent_reason(sit(), RUNNING), "check_running")
        self.assertEqual(sa.consent_reason(sit(), NOT_CHECKED), "check_not_possible")
        self.assertEqual(sa.consent_reason(sit(version=11), ENDED_CLEAR), "publication_changed")
        self.assertIsNone(sa.consent_reason(sit(), ENDED_CLEAR))
        self.assertIsNone(sa.consent_reason(sit(), sa.Claim(10, "ended", "full-findings")))

    def test_restricted_asks_only_by_the_policy(self):
        self.assertIsNone(sa.consent_reason(sit(), ENDED_RESTRICTED, ask_restricted=False))
        self.assertEqual(sa.consent_reason(sit(), ENDED_RESTRICTED, ask_restricted=True), "check_restricted")

    def test_no_page_claim_asks_on_the_gateway_facts_only(self):
        self.assertIsNone(sa.consent_reason(sit(), NONE))
        self.assertIsNone(sa.consent_reason(sit(), None))
        self.assertEqual(sa.consent_reason(sit(verified=False), NONE), "unverified")


class TestOffers(unittest.TestCase):
    def test_unchecked_always_continue_and_limited_only_where_they_fit(self):
        self.assertEqual(sa.offers_for(sit(), RUNNING), ("continue", "unchecked"))
        self.assertEqual(sa.offers_for(sit(verified=False), RUNNING), ("unchecked",))
        self.assertEqual(sa.offers_for(sit(version=11), RUNNING), ("unchecked",), "another publication")
        self.assertEqual(sa.offers_for(sit(start_line=7), RUNNING), ("unchecked",))
        self.assertEqual(sa.offers_for(sit(), NOT_CHECKED), ("unchecked",))
        self.assertEqual(sa.offers_for(sit(), ENDED_RESTRICTED, ask_restricted=True), ("limited", "unchecked"))
        self.assertEqual(sa.offers_for(sit(), ENDED_RESTRICTED, ask_restricted=False), ("unchecked",))


def open_ask(offers=("continue", "unchecked"), attempt=4, conn="k1", version=10, run_seq=3, digest=DIGEST,
             action="start", start_line=0):
    return sa.OpenAsk(ask_id=9, conn=conn, attempt=attempt, program_id="E.1", version=version, verified=True,
                      why=None, reason="check_running", action=action, start_line=start_line, offers=offers,
                      job_digest=digest, run_seq=run_seq)


def redeem(ask, **over):
    kw = dict(conn="k1", attempt=4, program_id="E.1", active_program_id="E.1", action="start", start_line=0,
              digest=DIGEST, consent={"ask_id": 9, "kind": "continue"}, run_seq=3)
    kw.update(over)
    return sa.redeem(ask, **kw)


class TestRedemption(unittest.TestCase):
    def test_the_positive_chain_entry_record_write(self):
        """THE positive case (Codex R503 A): redeemed once at the entry, the
        same proof matches at the record and at the write."""
        proof = redeem(open_ask())
        self.assertIsNotNone(proof)
        for point in ("entry", "record", "write"):
            with self.subTest(point=point):
                self.assertEqual(sa.decide(sit(), RUNNING, proof, DIGEST), sa.Go(needed=True))

    def test_every_binding(self):
        cases = {
            "another attempt": dict(attempt=5), "another connection": dict(conn="k2"),
            "another program": dict(program_id="E.2"), "the load changed": dict(active_program_id="E.2"),
            "another action": dict(action="step"), "another line": dict(start_line=3),
            "another job": dict(digest="x"), "a run since the ask": dict(run_seq=4),
            "another ask": dict(consent={"ask_id": 8, "kind": "continue"}),
            "a kind not offered": dict(consent={"ask_id": 9, "kind": "limited"}),
            "no consent": dict(consent=None),
        }
        for name, over in cases.items():
            with self.subTest(name):
                self.assertIsNone(redeem(open_ask(), **over))

    def test_a_page_never_widens_an_ask(self):
        self.assertIsNone(redeem(open_ask(offers=("unchecked",)), consent={"ask_id": 9, "kind": "continue"}))
        self.assertIsNotNone(redeem(open_ask(offers=("unchecked",)), consent={"ask_id": 9, "kind": "unchecked"}))

    def test_continue_is_bound_to_its_publication_unchecked_is_not(self):
        cont = redeem(open_ask())
        unch = redeem(open_ask(), consent={"ask_id": 9, "kind": "unchecked"})
        moved = sit(version=11)
        self.assertIsInstance(sa.decide(moved, RUNNING, cont, DIGEST), sa.Ask, "continue for v10 at v11")
        self.assertEqual(sa.decide(moved, RUNNING, unch, DIGEST), sa.Go(needed=True))
        unverified = sit(verified=False, why="another tool start")
        self.assertIsInstance(sa.decide(unverified, RUNNING, cont, DIGEST), sa.Ask,
                              "a consent given verified never covers unverified")
        self.assertEqual(sa.decide(unverified, RUNNING, unch, DIGEST), sa.Go(needed=True))

    def test_an_improved_situation_is_an_ordinary_start(self):
        unch = redeem(open_ask(), consent={"ask_id": 9, "kind": "unchecked"})
        self.assertEqual(sa.decide(sit(), ENDED_CLEAR, unch, DIGEST), sa.Go(needed=False))

    def test_limited_needs_its_restricted_claim(self):
        lim = redeem(open_ask(offers=("limited", "unchecked")), consent={"ask_id": 9, "kind": "limited"})
        self.assertEqual(sa.decide(sit(), ENDED_RESTRICTED, lim, DIGEST, ask_restricted=True), sa.Go(needed=True))
        self.assertIsInstance(sa.decide(sit(), RUNNING, lim, DIGEST, ask_restricted=True), sa.Ask)

    def test_rfl_job_binding(self):
        job = {"file": "/p.ngc", "version": 10, "line": 7, "pre_tool": 3, "safe_z": True}
        d = sa.job_digest("rfl", 7, job)
        self.assertNotEqual(d, sa.job_digest("rfl", 7, {**job, "pre_tool": 4}), "a changed frozen option")
        ask = open_ask(offers=("unchecked",), digest=d, action="rfl", start_line=7)
        proof = redeem(ask, action="rfl", start_line=7, digest=d, consent={"ask_id": 9, "kind": "unchecked"})
        self.assertIsNotNone(proof)
        rfl = sit(action="rfl", start_line=7)
        self.assertEqual(sa.decide(rfl, RUNNING, proof, d), sa.Go(needed=True))
        self.assertEqual(sa.decide(sit(verified=False, version=12, action="rfl", start_line=7), RUNNING, proof, d),
                         sa.Go(needed=True), "a later publication is covered by the broad consent")
        self.assertIsInstance(sa.decide(rfl, RUNNING, proof, sa.job_digest("rfl", 7, {})), sa.Ask)


class TestAskBook(unittest.TestCase):
    def issue(self, book, attempt=4):
        return book.issue(conn="k1", attempt=attempt, sit=sit(), claim=RUNNING,
                          ask=sa.Ask("check_running", None, ("continue", "unchecked")), digest=DIGEST, run_seq=3)

    def test_redeemed_once_and_a_second_job_finds_nothing(self):
        book = sa.AskBook()
        oa = self.issue(book)
        got = book.take("k1", 4, True)
        self.assertEqual(got, oa, "the confirming command of the same attempt is exempt from voiding")
        proof = redeem(got, consent={"ask_id": oa.ask_id, "kind": "continue"})
        self.assertIsNotNone(proof)
        book.consume("k1", oa.ask_id)
        self.assertIsNone(book.take("k1", 4, True), "consumed")

    def test_a_new_attempt_voids_the_old_ask(self):
        book = sa.AskBook()
        self.issue(book)
        self.assertIsNone(book.take("k1", 5, True))
        self.assertIsNone(book.take("k1", 4, True), "voided for good")

    def test_the_same_attempt_without_a_consent_asks_anew(self):
        book = sa.AskBook()
        self.issue(book)
        self.assertIsNone(book.take("k1", 4, False))
        self.assertEqual(book.open, {})

    def test_the_connection_end_drops_it_and_ids_grow(self):
        book = sa.AskBook()
        a = self.issue(book)
        b = self.issue(book)
        self.assertGreater(b.ask_id, a.ask_id)
        book.drop_conn("k1")
        self.assertEqual(book.open, {})


class TestReply(unittest.TestCase):
    def test_new_and_old_clients(self):
        oa = open_ask()
        r = sa.ask_reply(oa, "record", old_client=False)
        self.assertEqual((r["ok"], r["error"], r["ask"]["at"], r["ask"]["offers"]),
                         (False, sa.ASK_ERROR, "record", ["continue", "unchecked"]))
        self.assertEqual(r["ask"]["attempt"], 4)
        self.assertEqual(sa.ask_reply(oa, "entry", old_client=True),
                         {"ok": False, "error": "Reload the page to confirm this start"})
        self.assertLessEqual(len(sa.ASK_ERROR), 60)
        self.assertLessEqual(len(sa.OLD_CLIENT_ERROR), 60)


if __name__ == "__main__":
    unittest.main()
