import unittest
from datetime import datetime, timedelta

from utils.funcs_vis_count_noseller_time import _absence_by_hour


def dt(value):
    return datetime.strptime('260913' + value, '%y%m%d%H%M%S')


class AbsenceByHourTests(unittest.TestCase):
    def test_qualifying_interval_is_split_at_hour_boundary(self):
        appearances = [dt('165500'), dt('170500')]
        appearances.extend(dt('17' + minute + '00') for minute in
                           ('10', '15', '20', '25', '30', '35', '40', '45', '50', '55', '59'))

        result = _absence_by_hour(appearances, '260913', 16, 18, 10)

        self.assertEqual(result, {'16': 5, '17': 5})

    def test_interval_below_threshold_is_not_counted_across_boundary(self):
        appearances = [dt('165600'), dt('170500')]
        appearances.extend(dt('17' + minute + '00') for minute in
                           ('10', '15', '20', '25', '30', '35', '40', '45', '50', '55', '59'))

        result = _absence_by_hour(appearances, '260913', 16, 18, 10)

        self.assertEqual(result, {'16': 0, '17': 0})

    def test_long_interval_is_distributed_without_overflow_heuristic(self):
        result = _absence_by_hour(
            [dt('163000'), dt('183000')], '260913', 16, 18, 10)

        self.assertEqual(result, {'16': 30, '17': 60})

    def test_opening_gap_remains_optional(self):
        appearances = [dt('102000')]
        appearances.extend(dt('10' + minute + '00') for minute in
                           ('25', '30', '35', '40', '45', '50', '55', '59'))

        counted = _absence_by_hour(
            appearances, '260913', 10, 11, 10, count_opening_gap=True)
        ignored = _absence_by_hour(
            appearances, '260913', 10, 11, 10, count_opening_gap=False)

        self.assertEqual(counted, {'10': 20})
        self.assertEqual(ignored, {'10': 0})

    def test_chm_17_hour_regression(self):
        appearances = [dt(value) for value in (
            '170048', '170132', '170218', '170432', '170518', '170602', '170648',
            '172148', '172233', '172317', '173647', '173733', '181418')]
        current = dt('181918')
        while current <= dt('185918'):
            appearances.append(current)
            current += timedelta(minutes=5)

        result = _absence_by_hour(appearances, '260913', 17, 19, 10)

        self.assertEqual(result, {'17': 51, '18': 14})


if __name__ == '__main__':
    unittest.main()
