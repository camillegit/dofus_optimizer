import json

import pandas as pd

from src.config import WEAPON_TYPES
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


def weapon(**fields):
    return {'id': 1, 'name': {'fr': 'x'}, 'typeId': 7, 'apCost': 4, 'minRange': 1, 'range': 1,
            'maxCastPerTurn': 1, 'criticalHitProbability': 15, 'criticalHitBonus': 8, **fields}


def test_weapon_fields_and_damage_lines():
    entry = parse_item_data(weapon(effects=[
        {'characteristic': -1, 'effectId': 99, 'from': 26, 'to': 31},
        {'characteristic': -1, 'effectId': 93, 'from': 5, 'to': 0},       # fixed life steal
        {'characteristic': 11, 'effectId': 125, 'from': 301, 'to': 350},
    ]))
    assert (entry['arme_pa'], entry['arme_po_max'], entry['arme_lancers']) == (4, 1, 1)
    assert (entry['arme_crit'], entry['arme_bonus_crit']) == (15, 8)
    assert json.loads(entry['arme_lignes']) == [['feu', 26, 31], ['air', 5, 5]]
    assert entry['characteristic_11'] == 350 and 'characteristic_-1' not in entry


def test_non_weapon_has_no_weapon_fields():
    entry = parse_item_data({'id': 2, 'name': {'fr': 'x'}, 'typeId': 16, 'effects': []})
    assert not any(k.startswith('arme_') for k in entry)


def test_processed_weapons():
    items, _ = load_data()
    phossile = items[items['nom'] == 'Marteau Phossile'].iloc[0]
    assert (phossile['arme_pa'], phossile['arme_crit'], phossile['arme_bonus_crit']) == (4, 15, 8)
    assert json.loads(phossile['arme_lignes']) == [['feu', 26, 31], ['air', 26, 31]]
    assert 'characteristic_-1' not in items.columns
    weapons = items[items['arme_pa'] > 0]
    assert len(weapons) > 500 and weapons['type'].isin(WEAPON_TYPES).all()
    assert (items.loc[items['arme_pa'] == 0, 'arme_lignes'] == '[]').all()
