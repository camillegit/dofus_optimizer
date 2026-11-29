"""Extracts classes (breeds): characteristic point costs and class spells, into data/processed/classes.json."""
import json

from .config import BASE_URL, CLASSES_FILE, PROCESSED_DIR
from .utils import fetch_all

STAT_COST_FIELDS = {
    'statsPointsForStrength': 'characteristic_10',
    'statsPointsForIntelligence': 'characteristic_15',
    'statsPointsForChance': 'characteristic_13',
    'statsPointsForAgility': 'characteristic_14',
    'statsPointsForVitality': 'characteristic_11',
    'statsPointsForWisdom': 'characteristic_12',
}


# Effects laying a trap / a start of turn glyph / an end of turn glyph; their damage is in the
# linked spell `diceNum`, grade `diceSide`
MARK_EFFECTS = {400, 401, 402}


def parse_effect(effect, linked=None):
    low, high = effect.get('diceNum', 0), effect.get('diceSide', 0)
    parsed = {
        'effet': effect.get('effectId'),
        'min': low,
        'max': max(low, high),
        'duree': effect.get('duration', 0),
        'declencheurs': effect.get('triggers'),
        'cibles': effect.get('targetMask'),
    }
    if effect.get('effectTriggerDuration'):
        parsed['duree_declenchement'] = effect['effectTriggerDuration']
    if effect.get('forClientOnly'):
        parsed['affichage'] = True           # only displayed, applied by the game under some condition
    zone = effect.get('zoneDescr') or {}
    if zone.get('shape') == 67 and zone.get('param2'):
        parsed['zone_min'] = zone['param2']  # ring: the targeted cell is not hit
    if parsed['effet'] in MARK_EFFECTS:
        level = (linked or {}).get((low, high), {})
        parsed['effets_lies'] = [parse_effect(e) for e in level.get('effects', [])
                                 if e.get('effectId') not in MARK_EFFECTS]
    return parsed


def linked_spell_ids(levels):
    """Spells holding the damage of the traps and glyphs laid by these raw spell levels."""
    return sorted({e['diceNum'] for level in levels for key in ('effects', 'criticalEffect')
                   for e in level.get(key, []) if e.get('effectId') in MARK_EFFECTS})


def parse_level(level, linked=None):
    return {
        'grade': level['grade'],
        'niveau_min': level.get('minPlayerLevel', 0),
        'pa': level.get('apCost'),
        'po_min': level.get('minRange'),
        'po_max': level.get('range'),
        'crit': level.get('criticalHitProbability', 0),
        'lancers_par_tour': level.get('maxCastPerTurn', 0),
        'lancers_par_cible': level.get('maxCastPerTarget', 0),
        'intervalle': level.get('minCastInterval', 0),
        'effets': [parse_effect(e, linked) for e in level.get('effects', [])],
        'effets_critiques': [parse_effect(e, linked) for e in level.get('criticalEffect', [])],
    }


def chunks(values, size=40):
    for start in range(0, len(values), size):
        yield values[start:start + size]


def extract_classes():
    breeds = fetch_all(f"{BASE_URL}/breeds", desc="Fetching classes")
    # breedSpellsId only lists one spell of each pair of variants
    variants = fetch_all(f"{BASE_URL}/spell-variants", desc="Fetching spell variants")
    variant_of = {sid: v['id'] for v in variants for sid in v['spellIds']}
    breed_spells = {
        b['id']: list(dict.fromkeys(b.get('breedSpellsId', []) + [sid for v in variants if v['breedId'] == b['id']
                                                                  for sid in v['spellIds']]))
        for b in breeds
    }
    spell_ids = sorted({sid for ids in breed_spells.values() for sid in ids})

    spells, raw_levels, linked = {}, [], {}
    for ids in chunks(spell_ids):
        params = [("id[$in][]", i) for i in ids]
        for spell in fetch_all(f"{BASE_URL}/spells", params, desc="Fetching spells"):
            spells[spell['id']] = spell
        params = [("spellId[$in][]", i) for i in ids]
        raw_levels += fetch_all(f"{BASE_URL}/spell-levels", params, desc="Fetching spell levels")
    for ids in chunks(linked_spell_ids(raw_levels)):
        params = [("spellId[$in][]", i) for i in ids]
        for level in fetch_all(f"{BASE_URL}/spell-levels", params, desc="Fetching traps and glyphs"):
            linked[level['spellId'], level['grade']] = level
    levels = {}
    for level in raw_levels:
        levels.setdefault(level['spellId'], []).append(parse_level(level, linked))

    classes = {}
    for breed in breeds:
        classes[breed['id']] = {
            'id': breed['id'],
            'nom': breed['shortName']['fr'],
            'img': breed.get('img'),
            'couts': {char: breed.get(field, [[0, 1]]) for field, char in STAT_COST_FIELDS.items()},
            'sorts': [
                {
                    'id': sid,
                    'nom': spells[sid]['name']['fr'],
                    'img': spells[sid].get('img'),
                    'variante': variant_of.get(sid),
                    'niveaux': sorted(levels.get(sid, []), key=lambda lv: lv['grade']),
                }
                for sid in breed_spells[breed['id']] if sid in spells
            ],
        }

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    CLASSES_FILE.write_text(json.dumps(classes, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(f"Saved {len(classes)} classes and {len(spells)} spells to {CLASSES_FILE}")


if __name__ == "__main__":
    extract_classes()
