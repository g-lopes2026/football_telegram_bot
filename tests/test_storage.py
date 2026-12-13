import os
import tempfile
import unittest

from analysis.statistics import parse_rule
from database.storage import Storage
from handlers.commands import add_rule, apply_config


class StorageTests(unittest.TestCase):
    def test_settings_and_rules_survive_restart(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.sqlite3")
            s1 = Storage(path)
            s1.set_pref(5, "leagues", [71, 39])
            s1.set_paused(5, True)
            s1.save_rule(parse_rule({"name": "r", "mode": "live", "conditions": [
                {"field": "minute", "op": ">", "value": 10}]}))
            s1.close()
            s2 = Storage(path)
            user = s2.get_user(5)
            self.assertEqual(user["prefs"]["leagues"], [71, 39])
            self.assertTrue(user["paused"])
            self.assertEqual(s2.list_rules()[0].name, "r")
            s2.close()

    def test_config_command_validation(self):
        st = Storage(":memory:")
        self.assertIn("ligadas", apply_config(st, 1, ["live", "on"]))
        self.assertIn("Uso", apply_config(st, 1, ["live", "talvez"]))
        self.assertIn("Uso", apply_config(st, 1, ["ligas", "abc"]))
        apply_config(st, 1, ["ligas", "71,", "39"])
        self.assertEqual(st.get_user(1)["prefs"]["leagues"], [39, 71])
        self.assertIn("Opções", apply_config(st, 1, ["mostrar", "foo"]))
        apply_config(st, 1, ["mostrar", "posse,alvo"])
        self.assertEqual(st.get_user(1)["prefs"]["show"], ["possession", "shots_on_target"])
        self.assertIn("desconhecida", apply_config(st, 1, ["xyz"]))

    def test_add_rule_accepts_smart_quotes_and_rejects_bad_json(self):
        st = Storage(":memory:")
        smart = '{“name”:“r1”,“mode”:“live”,“conditions”:[{“field”:“minute”,“op”:“>=”,“value”:5}]}'
        self.assertIn("salva", add_rule(st, 1, smart))
        self.assertIn("JSON inválido", add_rule(st, 1, "{nao e json"))
        self.assertIn("inválida", add_rule(st, 1, '{"name":"x","mode":"live","conditions":[]}'))

    def test_personal_rule_limit(self):
        st = Storage(":memory:")
        for i in range(10):
            add_rule(st, 1, '{"name":"r%d","mode":"live","conditions":[{"field":"minute","op":">","value":1}]}' % i)
        self.assertIn("Limite", add_rule(st, 1, '{"name":"extra","mode":"live","conditions":[{"field":"minute","op":">","value":1}]}'))


if __name__ == "__main__":
    unittest.main()
