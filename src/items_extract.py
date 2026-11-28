import json
from datetime import datetime

import pandas as pd

from .config import BASE_URL_ITEMS, DATA_DIR, EQUIP_TYPES, WEAPON_TYPES
from .utils import effect_value, fetch_all

# Weapon damage lines carry characteristic -1, the element is given by the effect id
WEAPON_DAMAGE_CHARACTERISTIC = -1
WEAPON_EFFECT_ELEMENT = {
    96: 'eau', 97: 'terre', 98: 'air', 99: 'feu', 100: 'neutre',      # damage
    91: 'eau', 92: 'terre', 93: 'air', 94: 'feu', 95: 'neutre',       # life steal
}


def parse_item_data(item: dict) -> dict | None:
    """Parse an item JSON object into a structured dictionary."""
    if not item or item.get("id") == 666:
        return None

    entry = {
        "id": item.get("id"),
        "nom": item.get("name", {}).get("fr"),
        "type": item.get("typeId"),
        "niveau": item.get("level"),
        "pano": item.get("itemSetId"),
        "condition": item.get("criterions") or None,
        "deux_mains": bool(item.get("twoHanded")),
        "img": item.get("img"),
    }

    weapon_lines = []
    for effect in item.get("effects", []):
        characteristic = effect.get("characteristic")
        from_value = effect.get("from")
        to_value = effect.get("to")
        if from_value is None or to_value is None:
            continue
        if characteristic == WEAPON_DAMAGE_CHARACTERISTIC:
            element = WEAPON_EFFECT_ELEMENT.get(effect.get("effectId"))
            if element:
                weapon_lines.append([element, from_value, max(from_value, to_value)])
        # Characteristic 0 holds non-stat effects (spell boosts, durability, mount data): skipped.
        elif characteristic:
            entry[f"characteristic_{characteristic}"] = effect_value(from_value, to_value)

    if item.get("typeId") in WEAPON_TYPES:
        entry.update({
            "arme_pa": item.get("apCost"),
            "arme_po_min": item.get("minRange"),
            "arme_po_max": item.get("range"),
            "arme_lancers": item.get("maxCastPerTurn"),
            "arme_crit": item.get("criticalHitProbability") or 0,
            "arme_bonus_crit": item.get("criticalHitBonus") or 0,
            "arme_lignes": json.dumps(weapon_lines),
        })

    return entry


def extract_items(types=EQUIP_TYPES):
    """Fetch and parse all equipment items (paginated API, filtered by type)."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = DATA_DIR / f"dofus_items_{timestamp}.parquet"

    params = [("typeId[$in][]", t) for t in types]
    raw_items = fetch_all(BASE_URL_ITEMS, params, desc="Fetching Items")
    all_items = [entry for entry in map(parse_item_data, raw_items) if entry]

    if all_items:
        pd.DataFrame(all_items).to_parquet(output_path, index=False)
    print(f"Saved {len(all_items)} items to {output_path}")


if __name__ == "__main__":
    extract_items()
