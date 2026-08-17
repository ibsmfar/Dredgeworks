import unittest

from killtrenches_analysis.cluster import cluster_launches
from killtrenches_analysis.features import FEATURE_COLUMNS


class ClusterTests(unittest.TestCase):
    def test_temporal_split_never_fits_on_later_launches(self) -> None:
        rows = []
        for index in range(120):
            group = 0.0 if index % 2 == 0 else 10.0
            row = {column: group for column in FEATURE_COLUMNS}
            row.update(
                {
                    "mint": f"mint-{index}",
                    "launch_timestamp": index,
                    "launch_slot": index,
                }
            )
            rows.append(row)
        assignments, diagnostics = cluster_launches(
            rows, train_fraction=0.75, min_cluster_size=10, min_samples=5
        )
        train_times = [row["launch_timestamp"] for row in assignments if row["split"] == "train"]
        test_times = [row["launch_timestamp"] for row in assignments if row["split"] == "test"]
        self.assertLess(max(train_times), min(test_times))
        self.assertEqual(diagnostics["train_launches"], 90)
        self.assertEqual(diagnostics["test_launches"], 30)


if __name__ == "__main__":
    unittest.main()
