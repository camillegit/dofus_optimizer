import pandas as pd

from src.items_extract import parse_item_data
from src.optimizer import load_data
from src.pano_extract import parse_pano_data
from src.utils import effect_value


def test_effect_value():
    assert effect_value(-20, 0) == -20       # fixed malus
    assert effect_value(50, 0) == 50         # fixed bonus
    assert effect_value(16, 20) == 20        # best roll
    assert effect_value(-30, -10) == -10     # best roll of a variable malus


def test_item_malus_is_kept():
    item = {'id': 55, 'name': {'fr': 'x'}, 'effects': [
        {'characteristic': 11, 'from': -20, 'to': 0},
        {'characteristic': 10, 'from': 16, 'to': 20},
    ]}
    entry = parse_item_data(item)
    assert entry['characteristic_11'] == -20 and entry['characteristic_10'] == 20


def test_set_malus_is_kept():
    item_set = {'id': 3, 'name': {'fr': 'x'}, 'effects': [[], [{'characteristic': 34, 'from': -20, 'to': 0}]]}
    assert parse_pano_data(item_set)['bonus_2_characteristic_34'] == -20


def test_processed_data_contains_maluses():
    items, panos = load_data()
    assert items.set_index('id').at[55, 'characteristic_11'] == -20
    bonus_cols = [c for c in panos.columns if c.startswith('bonus_')]
    assert isinstance(panos, pd.DataFrame) and (panos[bonus_cols] < 0).any(axis=None)
