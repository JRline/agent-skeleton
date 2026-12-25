"""Sample connectors, datasets and their data are extensions: the core never names one (AGENTS.md constraints)."""
import re
import unittest

from agent import config, connectors

CORE = ["agent", "kit", "scripts"]


class ExtensionBoundary(unittest.TestCase):
    def test_the_core_names_no_bundled_connector_or_dataset(self):
        names = set()
        for conn in connectors.all_connectors().values():
            names |= {conn.name, *conn.datasets}
        pattern = re.compile(r"\b(" + "|".join(map(re.escape, sorted(names))) + r")\b")
        found = []
        for part in CORE:
            path = config.ROOT / part
            for f in [path] if path.is_file() else path.rglob("*"):
                if f.suffix in (".py", ".md", ".html") and "__pycache__" not in f.parts:
                    for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                        if pattern.search(line):
                            found.append(f"{f.relative_to(config.ROOT)}:{n}: {line.strip()}")
        self.assertEqual(found, [], "move these into extensions/connectors/<name>/")

    def test_the_core_uses_no_sample_column_value_or_subject(self):
        """An example or a word list from one dataset steers the agent, and the kit, on every other one."""
        names = {"as_of_date", "partition_key"}
        for conn in connectors.all_connectors().values():
            for ds in conn.datasets.values():
                columns = [c for levels in ds.dimensions for c in levels] + list(ds.columns)
                names |= {c for c in columns if "_" in c}
                names |= {v for c in ds.columns.values() for v in c.values if len(v) > 3}
                names |= set(re.findall(r"'([^']{4,})'", ds.defaults))
        # what the samples are about, in words
        names |= {"RWA", "JPY", "CIB", "Global Markets", "Corporate Lending", "FX Forwards", "hedge fund", "counterparty",
                  "business line", "trading desk", "leverage exposure", "division"}
        names -= {"CLOSED"}      # also an everyday word
        pattern = re.compile(r"(?<!\w)(" + "|".join(map(re.escape, sorted(names))) + r")s?(?!\w)", re.I)
        found = []
        for part in CORE + ["content"]:
            for f in (config.ROOT / part).rglob("*"):
                if f.suffix in (".py", ".md", ".html") and "__pycache__" not in f.parts:
                    found += [f"{f.relative_to(config.ROOT)}:{n}: {m.group(0)}: {line.strip()[:90]}"
                              for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
                              if (m := pattern.search(line))]
        self.assertEqual(found, [], "use a placeholder such as <column>, or a made-up subject no sample has")

    def test_a_connectors_sample_inputs_come_from_its_own_module(self):
        self.assertIn("book_mapping.csv", connectors.sample_inputs())


if __name__ == "__main__":
    unittest.main()
