import tempfile
import unittest
from pathlib import Path

from leadscout import exporter
from leadscout.models import Lead, clean_phone
from leadscout.querygen import QueryGenError, parse_queries
from leadscout.store import Store


class ModelTests(unittest.TestCase):
    def test_phone_cleaning(self):
        self.assertEqual(clean_phone("98765 43210"), "+919876543210")
        self.assertEqual(clean_phone("0612-2345678"), "+916122345678")
        self.assertEqual(clean_phone("+91 98765-43210"), "+919876543210")
        self.assertEqual(clean_phone("919876543210"), "+919876543210")
        self.assertEqual(clean_phone("n/a"), "")

    def test_dedupe_key_prefers_domain_then_phone_then_name(self):
        self.assertEqual(Lead(name="A", website="https://www.x.example/").dedupe_key(), "d:x.example")
        self.assertTrue(Lead(name="A", phone="+91 98765 43210").dedupe_key().startswith("p:"))
        self.assertTrue(Lead(name="A", city="Patna").dedupe_key().startswith("n:"))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.dir.name) / "t.db")
        self.run_id = self.store.create_run("t", "shops", "Patna", 10, ["a", "b"], str(Path(self.dir.name) / "run"))

    def tearDown(self):
        self.dir.cleanup()

    def _task(self):
        return self.store.claim_task(self.run_id, set())

    def test_queries_are_cleaned_and_deduped(self):
        got = self.store.set_queries(self.run_id, ["  pharmacy   Patna ", "Pharmacy Patna", "", "bakery Patna"])
        self.assertEqual(got, ["pharmacy Patna", "bakery Patna"])

    def test_tasks_are_query_times_site(self):
        self.store.set_queries(self.run_id, ["q1", "q2"])
        self.assertEqual(self.store.create_tasks(self.run_id, ["a", "b"]), 4)
        self.assertEqual(self.store.create_tasks(self.run_id, ["a", "b"]), 0)  # idempotent

    def test_same_shop_from_two_sites_is_one_lead_found_by_both(self):
        self.store.set_queries(self.run_id, ["q1"])
        self.store.create_tasks(self.run_id, ["a", "b"])
        t1, t2 = self._task(), self._task()
        shop = dict(name="Sample Store", website="https://sample.example", city="Patna")
        self.store.add_leads(self.run_id, t1["id"], "a", [Lead(**shop)])
        self.store.add_leads(self.run_id, t2["id"], "b", [Lead(**shop, phone="98765 43210")])
        leads = self.store.leads(self.run_id)
        self.assertEqual(len(leads), 1)
        self.assertEqual(leads[0]["sources"], "a,b")
        self.assertEqual(leads[0]["phone"], "+919876543210")  # blank filled from the second sighting

    def test_leads_without_any_contact_are_dropped(self):
        self.store.set_queries(self.run_id, ["q1"])
        self.store.create_tasks(self.run_id, ["a"])
        t = self._task()
        kept, dropped = self.store.add_leads(self.run_id, t["id"], "a", [Lead(name="No Contact"), Lead(name="Has", phone="9876543210")])
        self.assertEqual((kept, dropped), (1, 1))

    def test_overlapping_queries_each_keep_their_own_results(self):
        self.store.set_queries(self.run_id, ["q1", "q2"])
        self.store.create_tasks(self.run_id, ["a"])
        t1, t2 = self._task(), self._task()
        shop = Lead(name="Shared", phone="9876543210")
        self.store.add_leads(self.run_id, t1["id"], "a", [shop])
        self.store.add_leads(self.run_id, t2["id"], "a", [Lead(name="Shared", phone="9876543210")])
        self.assertEqual(self.store.lead_count(self.run_id), 1)
        self.assertEqual(len(self.store.leads_for_query(t1["query_id"])), 1)
        self.assertEqual(len(self.store.leads_for_query(t2["query_id"])), 1)
        self.assertEqual(self.store.all_leads_with_queries(self.run_id)[0]["found_by_queries"].count(","), 1)

    def test_source_url_is_saved_and_the_first_link_is_kept(self):
        self.store.set_queries(self.run_id, ["q1", "q2"])
        self.store.create_tasks(self.run_id, ["a"])
        t1, t2 = self._task(), self._task()
        self.store.add_leads(self.run_id, t1["id"], "a", [Lead(name="Shop", phone="9876543210")])
        self.store.add_leads(self.run_id, t1["id"], "a", [Lead(name="Shop", phone="9876543210", source_url="https://maps/first")])
        self.store.add_leads(self.run_id, t2["id"], "a", [Lead(name="Shop", phone="9876543210", source_url="https://maps/second")])
        self.assertEqual(self.store.leads(self.run_id)[0]["source_url"], "https://maps/first")

    def test_icon_glyphs_are_stripped_from_text_fields(self):
        self.store.set_queries(self.run_id, ["q1"])
        self.store.create_tasks(self.run_id, ["a"])
        t = self._task()
        self.store.add_leads(self.run_id, t["id"], "a", [
            Lead(name="Shop", phone="9876543210", address="\uf54a · chowk, bajar Road"),
            Lead(name="Two", phone="9123456780", address="Q4VR+6G3 \ue52e")])
        self.assertEqual([l["address"] for l in self.store.leads(self.run_id)], ["chowk, bajar Road", "Q4VR+6G3"])

    def test_city_marks_are_saved_and_can_be_changed(self):
        self.assertEqual(self.store.city_marks(), [])
        self.store.set_city_mark("Ranchi", "Jharkhand", True)
        self.store.set_city_mark("Patna", "Bihar", False)
        self.store.set_city_mark("Ranchi", "Jharkhand", False)
        self.assertEqual(self.store.city_marks(), [{"city": "Patna", "state": "Bihar", "done": False},
                                                   {"city": "Ranchi", "state": "Jharkhand", "done": False}])

    def test_crashed_task_is_retried_and_a_block_does_not_use_an_attempt(self):
        self.store.set_queries(self.run_id, ["q1"])
        self.store.create_tasks(self.run_id, ["a"])
        t = self._task()
        self.store.reset_running(self.run_id)
        self.assertEqual(self._task()["id"], t["id"])
        self.store.release_task(t["id"], "captcha")
        self.assertEqual(self._task()["id"], t["id"])
        for _ in range(3):
            self.store.fail_task(t["id"], "boom")
            self.store.reset_running(self.run_id)
            self._task()
        self.store.fail_task(t["id"], "boom")
        self.assertIsNone(self._task())

    def test_blocked_site_is_skipped_but_others_continue(self):
        self.store.set_queries(self.run_id, ["q1"])
        self.store.create_tasks(self.run_id, ["a", "b"])
        self.assertEqual(self.store.claim_task(self.run_id, {"a"})["source"], "b")

    def test_csv_files_are_written_per_query_and_merged(self):
        self.store.set_queries(self.run_id, ["pharmacy Patna"])
        self.store.create_tasks(self.run_id, ["a"])
        t = self._task()
        self.store.add_leads(self.run_id, t["id"], "a", [Lead(name="X", phone="9876543210")])
        run = self.store.get_run(self.run_id)
        path = exporter.write_query_csv(self.store, run, self.store.get_query(t["query_id"]))
        self.assertEqual(path.name, "01_pharmacy-patna.csv")
        self.assertIn("+919876543210", path.read_text())
        self.assertIn("pharmacy Patna", exporter.write_all_csv(self.store, run).read_text())

    def test_combine_removes_duplicate_phones_and_sorts_by_name(self):
        self.store.set_queries(self.run_id, ["q1", "q2"])
        self.store.create_tasks(self.run_id, ["a"])
        t1, t2 = self._task(), self._task()
        # Different websites, so the store keeps them apart; the combine step must still merge them by phone.
        self.store.add_leads(self.run_id, t1["id"], "a", [
            Lead(name="zeta store", phone="9876543210", website="https://z.example"),
            Lead(name="Alpha", phone="9123456780")])
        self.store.add_leads(self.run_id, t2["id"], "a", [
            Lead(name="Zeta Store", phone="+91 98765 43210", address="Main Rd", website="https://other.example"),
            Lead(name="Beta", website="https://b.example")])
        run = self.store.get_run(self.run_id)
        paths = exporter.refresh_query_csvs(self.store, run)
        rows, total = exporter.combine_csvs(paths)
        self.assertEqual(total, 4)
        self.assertEqual([r["name"] for r in rows], ["Alpha", "Beta", "zeta store"])
        zeta = rows[2]
        self.assertEqual(zeta["address"], "Main Rd")
        self.assertEqual(zeta["found_by_queries"], "q1,q2")
        import io, zipfile
        names = zipfile.ZipFile(io.BytesIO(exporter.zip_query_csvs(paths))).namelist()
        self.assertEqual(names, ["01_q1.csv", "02_q2.csv"])


class CombinedNameTests(unittest.TestCase):
    def test_named_after_the_city(self):
        self.assertEqual(exporter.combined_filename({"region": "Patna, Bihar", "name": "x"}), "patna-all-data.csv")
        self.assertEqual(exporter.combined_filename({"region": "Navi Mumbai", "name": "x"}), "navi-mumbai-all-data.csv")
        self.assertEqual(exporter.combined_filename({"region": "", "name": "find-shops"}), "find-shops-all-data.csv")


class QueryParseTests(unittest.TestCase):
    def test_extracts_array_from_chatty_reply_and_caps(self):
        text = 'Sure! Here you go:\n```json\n["a b", "A B", "c d", 5, "e f"]\n```'
        self.assertEqual(parse_queries(text, 2), ["a b", "c d"])

    def test_rejects_non_lists(self):
        with self.assertRaises(QueryGenError):
            parse_queries("I cannot help with that.", 5)
        with self.assertRaises(QueryGenError):
            parse_queries("[]", 5)


if __name__ == "__main__":
    unittest.main()
