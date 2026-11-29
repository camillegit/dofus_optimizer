"""Class spells damage: per-spell damage, turn rotation and damage-maximizing stuff search.

Damage of a spell line (Dofus 2 formula, average roll):
    normal   = base * (100 + characteristic + power) / 100 + damage + elemental damage
    critical = base_crit * (100 + characteristic + power) / 100 + damage + elemental damage + critical damage
then multiplied by (100 + % spell damage) / 100 and (100 + % ranged or % melee damage) / 100,
and reduced by the target resistances: (dmg - fixed resistance) * (100 - % resistance) / 100.
Expected damage of a cast = (1 - p) * normal + p * critical, p = min(1, (spell crit + crit) / 100).

The expected damage is bilinear in the stuff (crit x stats, % damage x stats). The search
linearizes it around the current stuff (exact partial derivatives), solves the MILP, updates the
rotation and repeats; every stuff is evaluated with the exact formula and the best one is kept.
"""
import json
import math
import re
from dataclasses import dataclass, field

from pulp import LpAffineExpression, LpVariable

try:
    from . import classes
    from .config import WEAPON_TYPES
    from .optimizer import compute_stats, solve
except ImportError:  # run as a script
    import classes
    from config import WEAPON_TYPES
    from optimizer import compute_stats, solve

# element -> (damage effect, life steal effect, characteristic, elemental damage, % resistance, fixed resistance)
ELEMENTS = {
    'terre': (97, 92, 'characteristic_10', 'characteristic_88', 'characteristic_33', 'characteristic_54'),
    'feu': (99, 94, 'characteristic_15', 'characteristic_89', 'characteristic_34', 'characteristic_55'),
    'eau': (96, 91, 'characteristic_13', 'characteristic_90', 'characteristic_35', 'characteristic_56'),
    'air': (98, 93, 'characteristic_14', 'characteristic_91', 'characteristic_36', 'characteristic_57'),
    'neutre': (100, 95, 'characteristic_10', 'characteristic_92', 'characteristic_37', 'characteristic_58'),
}
EFFECT_ELEMENT = {effect: element for element, ids in ELEMENTS.items() for effect in ids[:2]}

POWER, DAMAGE, CRIT, CRIT_DAMAGE = 'characteristic_25', 'characteristic_16', 'characteristic_18', 'characteristic_86'
SPELL_DAMAGE, RANGED_DAMAGE, MELEE_DAMAGE = 'characteristic_123', 'characteristic_120', 'characteristic_125'
WEAPON_DAMAGE = 'characteristic_122'
PA = 'characteristic_1'

DAMAGE_STATS = sorted({ids[2] for ids in ELEMENTS.values()} | {ids[3] for ids in ELEMENTS.values()}
                      | {POWER, DAMAGE, CRIT, CRIT_DAMAGE, SPELL_DAMAGE, WEAPON_DAMAGE, RANGED_DAMAGE, MELEE_DAMAGE})


@dataclass
class Line:
    element: str
    low: int
    high: int
    crit_low: int
    crit_high: int
    hits: float = 1.0         # expected number of hits per cast (deferred effects)
    kind: str = 'direct'      # direct, poison or glyphe


@dataclass
class Spell:
    id: int
    name: str
    img: str
    pa: int
    crit: int                 # base critical chance (%)
    max_casts: int            # per turn, against a single target (None = unlimited)
    melee: bool
    lines: list = field(default_factory=list)
    variant: int = None       # pair of variants: only one of the two can be used
    weapon: bool = False      # weapon hit: % weapon damage instead of % spell damage

    @property
    def elements(self):
        return sorted({line.element for line in self.lines})

    @property
    def main_element(self):
        weight = {}
        for line in self.lines:
            weight[line.element] = weight.get(line.element, 0) + (line.low + line.high) * line.hits
        return max(weight, key=weight.get)


@dataclass
class Deferred:
    """Probability that a deferred effect still hits from one turn to the next (first hit certain)."""
    poison: float = 0.9
    glyphe: float = 0.5

    def hits(self, kind, duration):
        keep = getattr(self, kind)
        return sum(keep ** turn for turn in range(max(1, duration or 1)))


POISON_TRIGGERS = {'TB', 'TE'}          # start / end of the target's turn
GLYPHS = {401, 402}
PER_MP_POISONS = {13517}                # Chardons Ardents: damage depends on the MP used by the target
# Elemental glyphs of the Féca: a single one per turn
EXCLUSIVE_SPELLS = {sid: -1 for sid in (12992, 12990, 12987, 12985, 13013, 13023, 13021, 13025)}

# Target mask letters of a standard enemy (player or monster); J/j are summons, a/c allies and caster
ENEMY_TARGETS = {'A', 'L', 'M', 'D', 'H'}
LOW_LIFE = re.compile(r'^\*?V\d')                  # target below a % of its life (vN: above)
REQUIRED_CONDITION = re.compile(r'^\*?[EF]\d')     # target / caster must have a state, or be a given creature


def hits_standard_enemy(mask):
    """Whether an effect applies to an ordinary enemy (no state, not a summon, above half its life).

    Several lines of a spell are often alternatives depending on the target (summons, states):
    only the lines applying to an ordinary enemy are counted.
    """
    tokens = [t for t in (mask or 'A').split(',') if t]
    if any(REQUIRED_CONDITION.match(t) or LOW_LIFE.match(t) for t in tokens):
        return False
    return bool(ENEMY_TARGETS & set(tokens))


def damage_lines(effects):
    """Immediate damage / life steal lines hitting an ordinary enemy: [(element, min, max)].

    Display-only lines describe conditional damage (pushed target, state...) next to the real line;
    they are kept only when the spell has no other line.
    """
    lines = [
        e for e in effects
        if e['effet'] in EFFECT_ELEMENT and e.get('declencheurs') == 'I' and not e.get('duree')
        and hits_standard_enemy(e.get('cibles'))
    ]
    real = [e for e in lines if not e.get('affichage')] or lines
    return [(EFFECT_ELEMENT[e['effet']], e['min'], e['max']) for e in real]


def deferred_lines(effects, deferred):
    """Poison and glyph lines hitting an ordinary enemy: [(element, min, max, hits, kind)].

    A ring around a target already hit by the spell misses that target. Portal-only poisons
    (mask R) are left out, identical poison lines are alternatives.
    """
    damaging = [e for e in effects if e['effet'] in EFFECT_ELEMENT and hits_standard_enemy(e.get('cibles'))]
    hits_center = any(not e.get('zone_min') for e in damaging)
    lines = []
    for e in damaging:
        if (e.get('declencheurs') not in POISON_TRIGGERS or 'R' in e['cibles'].split(',')
                or (e.get('zone_min') and hits_center)):
            continue
        line = (EFFECT_ELEMENT[e['effet']], e['min'], e['max'],
                deferred.hits('poison', e.get('duree_declenchement')), 'poison')
        if line not in lines:
            lines.append(line)
    for e in effects:
        if e['effet'] in GLYPHS and hits_standard_enemy(e.get('cibles')):
            hits = deferred.hits('glyphe', e.get('duree'))
            lines += [(*line, hits, 'glyphe') for line in damage_lines(e.get('effets_lies', []))]
    return lines


def class_spells(breed, level, deferred=None):
    """Damage spells of a class available at a character level, with `deferred` effects if given."""

    def lines_of(effects, spell_id):
        lines = [(*line, 1.0, 'direct') for line in damage_lines(effects)]
        if deferred and spell_id not in PER_MP_POISONS:
            lines += deferred_lines(effects, deferred)
        return lines

    spells = []
    for spell in classes.get_class(breed)['sorts']:
        lv = classes.spell_level(spell, level)
        if lv is None:
            continue
        normal = lines_of(lv['effets'], spell['id'])
        if not normal:
            continue
        critical = lines_of(lv['effets_critiques'], spell['id'])
        if [line[3:] for line in critical] != [line[3:] for line in normal]:
            critical = normal
        limits = [n for n in (lv['lancers_par_tour'], lv['lancers_par_cible']) if n]
        if lv.get('intervalle'):
            limits.append(1)
        spells.append(Spell(
            id=spell['id'], name=spell['nom'], img=spell.get('img'), pa=lv['pa'], crit=lv['crit'],
            max_casts=min(limits) if limits else None, melee=(lv['po_max'] or 0) <= 1,
            lines=[Line(el, lo, hi, crit[1], crit[2], hits, kind)
                   for (el, lo, hi, hits, kind), crit in zip(normal, critical)],
            variant=EXCLUSIVE_SPELLS.get(spell['id'], spell.get('variante')),
        ))
    return spells


def weapon_attack(item):
    """Hit of a weapon item (row of the items table) as a rotation action, None without damage line.

    Ids are negative (-item id) to never collide with spell ids. The critical bonus of the weapon
    is added to the base of every damage line.
    """
    lines = json.loads(item.get('arme_lignes') or '[]')
    pa = int(item.get('arme_pa') or 0)
    if not lines or pa <= 0:
        return None
    bonus = int(item.get('arme_bonus_crit') or 0)
    casts = int(item.get('arme_lancers') or 0)
    return Spell(
        id=-int(item['id']), name=item['nom'], img=item.get('img'), pa=pa, crit=int(item.get('arme_crit') or 0),
        max_casts=casts or None, melee=(item.get('arme_po_max') or 0) <= 1,
        lines=[Line(el, lo, hi, lo + bonus, hi + bonus) for el, lo, hi in lines], weapon=True,
    )


@dataclass
class Target:
    """Resistances of the target: element -> (% resistance, fixed resistance)."""
    name: str = 'sans résistance'
    resistances: dict = field(default_factory=dict)


def line_damage(base, line, stats, critical):
    _, _, char, elem_damage, _, _ = ELEMENTS[line.element]
    value = base * (100 + stats.get(char, 0) + stats.get(POWER, 0)) / 100
    value += stats.get(DAMAGE, 0) + stats.get(elem_damage, 0)
    if critical:
        value += stats.get(CRIT_DAMAGE, 0)
    return value


def after_target(value, element, target):
    percent, fixed = (target.resistances.get(element, (0, 0)) if target else (0, 0))
    return max(0.0, (value - fixed) * (100 - percent) / 100)


def multiplier(spell, stats):
    distance = stats.get(MELEE_DAMAGE if spell.melee else RANGED_DAMAGE, 0)
    percent = stats.get(WEAPON_DAMAGE if spell.weapon else SPELL_DAMAGE, 0)
    return (100 + percent) / 100 * (100 + distance) / 100


def crit_chance(spell, stats):
    if spell.crit <= 0:
        return 0.0
    return min(1.0, max(0.0, (spell.crit + stats.get(CRIT, 0)) / 100))


def spell_damage(spell, stats, target=None, kinds=None):
    """Per cast: normal / critical (min, max) of one hit of every line, expected damage over all hits.

    `kinds` limits the damage to some kinds of lines.
    """
    mult = multiplier(spell, stats)

    def total(critical, pick, weighted=False):
        value = 0.0
        for line in spell.lines:
            if kinds and line.kind not in kinds:
                continue
            base = pick(line)
            raw = line_damage(base, line, stats, critical)
            value += after_target(raw * mult, line.element, target) * (line.hits if weighted else 1)
        return value

    normal = (total(False, lambda l: l.low), total(False, lambda l: l.high))
    crit = (total(True, lambda l: l.crit_low), total(True, lambda l: l.crit_high))
    p = crit_chance(spell, stats)
    mean_normal = (total(False, lambda l: l.low, True) + total(False, lambda l: l.high, True)) / 2
    mean_crit = (total(True, lambda l: l.crit_low, True) + total(True, lambda l: l.crit_high, True)) / 2
    expected = (1 - p) * mean_normal + p * mean_crit
    return {'normal': normal, 'critique': crit, 'chance_critique': p, 'esperance': expected}


def best_rotation(spells, stats, pa, target=None):
    """Turn rotation maximizing expected damage with `pa` action points: {spell id: casts}."""
    return max(_rotations(spells, stats, pa, target), key=lambda b: b[0])[1]


def _rotations(spells, stats, pa, target=None):
    """Best (damage, rotation) for every budget of 0..pa action points (cost at most the budget)."""
    pa = int(pa)
    value = {s.id: spell_damage(s, stats, target)['esperance'] for s in spells}
    groups = {}
    for spell in spells:
        if spell.pa > 0:
            groups.setdefault(('spell', spell.id) if spell.variant is None else spell.variant, []).append(spell)
    # Bounded knapsack by dynamic programming over action points, one spell per pair of variants
    best = [(0.0, {})] * (pa + 1)
    for group in groups.values():
        start = best
        for spell in group:
            current = start
            casts = spell.max_casts if spell.max_casts is not None else pa // spell.pa
            for _ in range(casts):
                new = list(current)
                for budget in range(spell.pa, pa + 1):
                    prev_value, prev_rot = current[budget - spell.pa]
                    candidate = prev_value + value[spell.id]
                    if candidate > new[budget][0] + 1e-9:
                        rot = dict(prev_rot)
                        rot[spell.id] = rot.get(spell.id, 0) + 1
                        new[budget] = (candidate, rot)
                current = new
            best = [max(b, c, key=lambda x: x[0]) for b, c in zip(best, current)]
    return best


def weapon_actions(model):
    """Hit of every weapon of the model with a damage line: {item id: action}, cached on the model."""
    if 'weapon_actions' not in model._cache:
        rows = model.items[model.items['type'].isin(WEAPON_TYPES)]
        actions = {i: weapon_attack({**row.to_dict(), 'id': i}) for i, row in rows.iterrows()}
        model._cache['weapon_actions'] = {i: a for i, a in actions.items() if a is not None}
    return model._cache['weapon_actions']


def weapon_gains(spells, actions, stats, pa, target=None):
    """Damage each weapon adds to the best spell rotation: {item id: gain}, positive gains only.

    With k hits of a weapon, the spells use the action points left: the spell knapsack is solved
    once for every budget, each weapon then only tries its numbers of hits.
    """
    pa = int(pa)
    best = [value for value, _ in _rotations(spells, stats, pa, target)]
    gains = {}
    for item_id, hit in actions.items():
        value = spell_damage(hit, stats, target)['esperance']
        casts = min(hit.max_casts or pa, pa // hit.pa)
        gain = max(k * value + best[pa - k * hit.pa] for k in range(casts + 1)) - best[pa]
        if gain > 1e-9:
            gains[item_id] = gain
    return gains


def rotation_damage(spells, rotation, stats, target=None):
    by_id = {s.id: s for s in spells}
    return sum(n * spell_damage(by_id[sid], stats, target)['esperance'] for sid, n in rotation.items())


def gradient(spells, rotation, stats, target=None):
    """Exact partial derivatives of the rotation damage (multilinear in each characteristic)."""
    base = rotation_damage(spells, rotation, stats, target)
    grad = {}
    for char in DAMAGE_STATS:
        shifted = dict(stats)
        shifted[char] = shifted.get(char, 0) + 1
        delta = rotation_damage(spells, rotation, shifted, target) - base
        if abs(delta) > 1e-9:
            grad[char] = delta
    return grad


@dataclass
class DamageResult:
    result: object
    stats: dict
    rotation: dict
    damage: float                       # expected damage of the rotation (worst target if several)
    per_target: dict = field(default_factory=dict)
    spells: list = field(default_factory=list)
    score: float = 0.0                  # damage + secondary weighted stats: what the search maximizes


def equipped_weapon(model, result):
    """Action of the weapon worn in a solution, None without weapon or without damage line."""
    for item_id in result.items:
        row = model.items.loc[item_id]
        if row['type'] in WEAPON_TYPES:
            return weapon_attack({**row.to_dict(), 'id': item_id})
    return None


def evaluate(model, result, spells, targets, extra_weights=None, weapon=True):
    """Exact damage of a solution. With `weapon`, the hit of the worn weapon joins the rotation."""
    extra_weights = extra_weights or {}
    hit = equipped_weapon(model, result) if weapon else None
    spells = spells + [hit] if hit else spells
    stats = compute_stats(model, result, DAMAGE_STATS + [PA])
    per_target = {}
    rotations = {}
    for target in targets:
        rotation = best_rotation(spells, stats, stats[PA], target)
        rotations[target.name] = rotation
        per_target[target.name] = rotation_damage(spells, rotation, stats, target)
    worst = min(per_target, key=per_target.get)
    secondary = compute_stats(model, result, list(extra_weights))
    score = per_target[worst] + sum(w * secondary[c] for c, w in extra_weights.items())
    return DamageResult(result, stats, rotations[worst], per_target[worst], per_target, spells, score)


def set_objective(model, grads, extra_weights, gains=None):
    """Objective: worst-case linearized damage over targets (+ secondary weighted stats).

    `gains` (one dict per target, {item id: damage}) is the damage each weapon adds when worn.
    """
    gains = gains or [{} for _ in grads]
    secondary = LpAffineExpression([(model.stat_var(c), w) for c, w in extra_weights.items()])
    secondary -= model.cost_penalty()

    def damage(k):
        expr = LpAffineExpression([(model.stat_var(c), g) for c, g in grads[k].items()])
        return expr + LpAffineExpression([(model.item_vars[i], g) for i, g in gains[k].items()])

    if len(grads) == 1:
        model.problem.setObjective(damage(0) + secondary)
        return
    # max t s.t. t <= damage_target for every target (robust stuff)
    worst = model._cache.get('worst_damage')
    if worst is None:
        worst = model._cache['worst_damage'] = LpVariable('worst_damage')
    for name in [c.name for c in model.problem.constraints.values() if c.name and c.name.startswith('Robust_')]:
        del model.problem.constraints[name]
    for k in range(len(grads)):
        model.problem.addConstraint(worst <= damage(k), f"Robust_{k}")
    model.problem.setObjective(worst + secondary)


def optimize_damage(model, spells, min_pa, targets=None, extra_weights=None, iterations=8, patience=2,
                    solver='cbc', starts=None, seeds=None, weapon=True):
    """Sequential linearization of the expected rotation damage. Returns the best DamageResult.

    The gradient is taken halfway between the previous linearization point and the new stuff
    (damping against oscillations); stops after `patience` iterations without improvement.
    Several starting points (characteristics of a reference stuff, e.g. the best single-element
    stuffs for a multi-element search) can be given; the best stuff over all runs is returned.
    `seeds` are item lists evaluated as such (characteristic points and exos re-optimized).
    With `weapon`, the hit of the worn weapon counts in the rotation.
    """
    best = None
    for items in (seeds or []):
        current = _evaluate_fixed(model, spells, min_pa, targets or [Target()], extra_weights or {}, solver, items,
                                  weapon)
        if current is not None and (best is None or current.score > best.score):
            best = current
    for start in (starts or [{}]):
        current = _optimize_from(model, spells, min_pa, targets or [Target()], extra_weights or {},
                                 iterations, patience, solver, start, weapon)
        if current is not None and (best is None or current.score > best.score):
            best = current
    return best


def _evaluate_fixed(model, spells, min_pa, targets, extra_weights, solver, items, weapon=True):
    """Best rotation damage of a given set of items (other decisions re-optimized once)."""
    fixed = set(items)
    saved = {i: (var.lowBound, var.upBound) for i, var in model.item_vars.items()}
    for i, var in model.item_vars.items():
        var.lowBound = var.upBound = 1 if i in fixed else 0
    try:
        return _optimize_from(model, spells, min_pa, targets, extra_weights, 2, 1, solver, {}, weapon)
    finally:
        for i, var in model.item_vars.items():
            var.lowBound, var.upBound = saved[i]


def _optimize_from(model, spells, min_pa, targets, extra_weights, iterations, patience, solver, start,
                   weapon=True):
    stats = {**model.base_stats, **start}
    actions = weapon_actions(model) if weapon else {}
    best, stall, hit = None, 0, None
    for _ in range(iterations):
        # Stats gradient of the rotation with the weapon worn last, plus the gain of every weapon
        grads, gains = [], []
        pa = max(stats.get(PA, 0), min_pa)
        acts = spells + [hit] if hit else spells
        for target in targets:
            rotation = best_rotation(acts, stats, pa, target)
            grads.append(gradient(acts, rotation, stats, target))
            gains.append(weapon_gains(spells, actions, stats, pa, target) if actions else {})
        if not any(grads) and not any(gains):
            return None
        set_objective(model, grads, extra_weights, gains)
        result = solve(model, solver=solver)
        if result.status != 'Optimal':
            return DamageResult(result, {}, {}, 0.0)
        current = evaluate(model, result, spells, targets, extra_weights, weapon)
        hit = equipped_weapon(model, result) if weapon else None
        if best is None or current.score > best.score + 1e-6:
            best, stall = current, 0
        else:
            stall += 1
            if stall >= patience:
                break
        chars = set(stats) | set(current.stats)
        stats = {c: (stats.get(c, 0) + current.stats.get(c, 0)) / 2 for c in chars}
    return best


def spells_report(spells, stats, rotation, target=None):
    """Rows for display: per spell damage (rounded down like in-game tooltips) and rotation casts."""
    rows = []
    for spell in spells:
        d = spell_damage(spell, stats, target)
        rows.append({
            'id': spell.id, 'nom': spell.name, 'img': spell.img, 'pa': spell.pa,
            'elements': spell.elements, 'arme': spell.weapon,
            'normal': [math.floor(v) for v in d['normal']],
            'critique': [math.floor(v) for v in d['critique']],
            'chance_critique': round(100 * d['chance_critique']),
            'esperance': round(d['esperance'], 1),
            'differe': sorted({line.kind for line in spell.lines} - {'direct'}),
            'touches': max((line.hits for line in spell.lines), default=1.0),
            'lancers': rotation.get(spell.id, 0),
        })
    return rows
