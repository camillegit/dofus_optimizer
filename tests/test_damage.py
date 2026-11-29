import pytest

from src.damage import (Deferred, Line, Spell, Target, best_rotation, class_spells, gradient, optimize_damage,
                        rotation_damage, spell_damage, weapon_attack)
from src.optimizer import Options, build_model, load_data
from tests.helpers import make_items, make_panos

FORCE, POWER, DO, CRIT, DOCRI, SPELLS_PCT = ('characteristic_10', 'characteristic_25', 'characteristic_16',
                                              'characteristic_18', 'characteristic_86', 'characteristic_123')
WEAPON_PCT, MELEE_PCT, FIRE = 'characteristic_122', 'characteristic_125', 'characteristic_15'


def spell(**kw):
    defaults = dict(id=1, name='Coup', img=None, pa=3, crit=10, max_casts=2, melee=False,
                    lines=[Line('terre', 10, 20, 15, 25)])
    return Spell(**{**defaults, **kw})


def test_spell_damage_formula():
    d = spell_damage(spell(), {FORCE: 100, DO: 5, DOCRI: 10, CRIT: 40})
    assert d['normal'] == (25, 45)                    # 10*2+5, 20*2+5
    assert d['critique'] == (45, 65)                  # 15*2+5+10, 25*2+5+10
    assert d['chance_critique'] == pytest.approx(0.5)
    assert d['esperance'] == pytest.approx(0.5 * 35 + 0.5 * 55)


def test_multiplier_and_resistances():
    target = Target('cible', {'terre': (50, 5)})
    d = spell_damage(spell(crit=0), {FORCE: 100, SPELLS_PCT: 10}, target)
    # (20 * 1.1 - 5) * 0.5 = 8.5 ; (40 * 1.1 - 5) * 0.5 = 19.5
    assert d['normal'] == pytest.approx((8.5, 19.5))
    assert d['chance_critique'] == 0


def test_rotation_knapsack():
    a = spell(id=1, pa=3, max_casts=2, lines=[Line('terre', 100, 100, 100, 100)], crit=0)
    b = spell(id=2, pa=4, max_casts=1, lines=[Line('terre', 150, 150, 150, 150)], crit=0)
    assert best_rotation([a, b], {}, 7) == {1: 1, 2: 1}
    assert best_rotation([a, b], {}, 6) == {1: 2}


def test_rotation_uses_one_spell_per_variant_pair():
    a = spell(id=1, pa=3, max_casts=1, lines=[Line('terre', 100, 100, 100, 100)], crit=0, variant=7)
    b = spell(id=2, pa=3, max_casts=1, lines=[Line('terre', 90, 90, 90, 90)], crit=0, variant=7)
    assert best_rotation([a, b], {}, 6) == {1: 1}
    b.variant = None
    assert best_rotation([a, b], {}, 6) == {1: 1, 2: 1}


def test_class_spells_include_both_variants():
    spells = {s.name: s for s in class_spells(8, 200)}
    assert 'Colère de Iop' in spells
    pairs = [s.variant for s in class_spells(8, 200)]
    assert all(v is not None for v in pairs)


def test_secondary_weights_decide_between_stuffs():
    # Same damage, the search must keep the stuff with the most vitality
    s = spell(crit=0, max_casts=3, lines=[Line('terre', 10, 10, 10, 10)])
    items = make_items([
        {'id': 1, 'type': 16, FORCE: 60, 'characteristic_11': 0},
        {'id': 2, 'type': 16, FORCE: 60, 'characteristic_11': 500},
    ])
    model = build_model(items, make_panos([{'id': 0}]), Options(pa=0, pm=0))
    best = optimize_damage(model, [s], 7, extra_weights={'characteristic_11': 0.5})
    assert best.result.items == [2]
    assert best.score == pytest.approx(best.damage + 250)


def test_gradient_is_exact_partial_derivative():
    s = spell(crit=0)
    grad = gradient([s], {1: 2}, {FORCE: 100})
    assert grad[FORCE] == pytest.approx(2 * 15 / 100)     # 2 casts * average base / 100
    assert grad[POWER] == pytest.approx(grad[FORCE])
    assert grad['characteristic_16'] == pytest.approx(2)


def test_alternative_lines_by_target():
    from src.damage import hits_standard_enemy
    assert hits_standard_enemy('A') and hits_standard_enemy('A,a') and hits_standard_enemy('L,M,l,m,c')
    assert hits_standard_enemy('A,e590') and hits_standard_enemy('*e7120,A')
    assert not hits_standard_enemy('J,j') and not hits_standard_enemy('A,E590') and not hits_standard_enemy('*E296,A')
    assert not hits_standard_enemy('a,e12') and not hits_standard_enemy('A,F3')
    iop = {s.name: s for s in class_spells(8, 200)}
    assert len(iop['Concentration'].lines) == 1 and iop['Concentration'].lines[0].low == 20
    assert len(iop['Tempête de Puissance'].lines) == 1


def test_feca_spells():
    spells = {s.name: s for s in class_spells(1, 200)}
    assert spells['Retour du Bâton'].elements == ['terre']
    assert spells['Langueur'].main_element == 'feu'
    assert all(s.pa > 0 for s in spells.values())


def test_optimize_damage_picks_best_exact_damage():
    # 7 base PA: 2 casts. Force hat: 0.5*16 + 0.5*96 = 56 per cast ; critical hat (100%): 60 per cast
    s = spell(crit=50, max_casts=3, lines=[Line('terre', 10, 10, 60, 60)])
    items = make_items([
        {'id': 1, 'type': 16, FORCE: 60},
        {'id': 2, 'type': 16, CRIT: 50},
    ])
    model = build_model(items, make_panos([{'id': 0}]), Options(pa=0, pm=0))
    best = optimize_damage(model, [s], 7)
    assert best.result.items == [2]
    assert best.rotation == {1: 2}
    assert best.damage == pytest.approx(120)


def weapon_row(**kw):
    row = dict(id=500, nom='Marteau', img=None, arme_pa=4, arme_po_min=1, arme_po_max=1, arme_lancers=1,
               arme_crit=20, arme_bonus_crit=5, arme_lignes='[["feu", 10, 20], ["terre", 4, 6]]')
    return {**row, **kw}


def test_weapon_attack_fields():
    w = weapon_attack(weapon_row())
    assert (w.id, w.pa, w.crit, w.max_casts, w.melee, w.weapon) == (-500, 4, 20, 1, True, True)
    assert w.lines == [Line('feu', 10, 20, 15, 25), Line('terre', 4, 6, 9, 11)]
    assert weapon_attack(weapon_row(arme_lancers=0)).max_casts is None
    assert not weapon_attack(weapon_row(arme_po_max=5)).melee
    assert weapon_attack(weapon_row(arme_lignes='[]')) is None
    assert weapon_attack(weapon_row(arme_pa=0)) is None


def test_weapon_damage_uses_weapon_percent_and_crit_bonus():
    w = weapon_attack(weapon_row(arme_lignes='[["feu", 10, 20]]'))
    stats = {FIRE: 100, DO: 5, DOCRI: 10, CRIT: 30, WEAPON_PCT: 20, SPELLS_PCT: 50, MELEE_PCT: 10}
    d = spell_damage(w, stats)
    mult = 1.2 * 1.1                                   # % weapon damage and % melee, not % spell damage
    assert d['normal'] == pytest.approx((25 * mult, 45 * mult))            # 10*2+5, 20*2+5
    assert d['critique'] == pytest.approx((45 * mult, 65 * mult))          # (10+5)*2+5+10, (20+5)*2+5+10
    assert d['chance_critique'] == pytest.approx(0.5)
    assert d['esperance'] == pytest.approx(0.5 * 35 * mult + 0.5 * 55 * mult)


def test_real_weapon_attack():
    items, _ = load_data()
    row = items[items['nom'] == 'Marteau Phossile'].iloc[0].to_dict()
    w = weapon_attack(row)
    assert (w.pa, w.crit, w.max_casts, w.melee) == (4, 15, 1, True)
    assert w.lines == [Line('feu', 26, 31, 34, 39), Line('air', 26, 31, 34, 39)]


def weapon_model(arme_pa=4):
    # The weapon carries some strength so that the search wears it (choosing it for its hit is 2.3)
    items = make_items([
        {'id': 500, 'type': 7, FORCE: 10, **{k: v for k, v in weapon_row(arme_pa=arme_pa).items()
                                            if k.startswith('arme_')}},
        {'id': 1, 'type': 16, FORCE: 100},
    ])
    return build_model(items, make_panos([{'id': 0}]), Options(pa=0, pm=0))


def test_worn_weapon_joins_rotation():
    s = spell(pa=3, max_casts=1, crit=0)
    model = weapon_model()
    best = optimize_damage(model, [s], 7)
    assert 500 in best.result.items
    assert best.rotation == {1: 1, -500: 1}
    assert any(a.weapon for a in best.spells)
    without = optimize_damage(model, [s], 7, weapon=False)
    assert without.rotation == {1: 1} and best.damage > without.damage


def test_weapon_left_out_without_enough_pa():
    s = spell(pa=3, max_casts=2, crit=0, lines=[Line('terre', 100, 100, 100, 100)])
    best = optimize_damage(weapon_model(arme_pa=5), [s], 7)
    assert best.rotation == {1: 2}                     # 3 + 3 PA, no 5 PA left for the weapon


def test_search_chooses_weapon_for_its_hit():
    arme = {k: v for k, v in weapon_row().items() if k.startswith('arme_')}
    items = make_items([
        {'id': 500, 'type': 7, FORCE: 0, **arme, 'arme_lignes': '[["terre", 200, 200]]'},   # hits hard, no stats
        {'id': 501, 'type': 7, FORCE: 50, **arme, 'arme_lignes': '[["terre", 1, 1]]'},      # stats, weak hit
        {'id': 1, 'type': 16, FORCE: 100},
    ])
    model = build_model(items, make_panos([{'id': 0}]), Options(pa=0, pm=0))
    s = spell(pa=3, max_casts=1, crit=0)
    best = optimize_damage(model, [s], 7)
    assert 500 in best.result.items and best.rotation.get(-500) == 1
    assert 501 in optimize_damage(model, [s], 7, weapon=False).result.items


def test_weapon_gains_reuse_spell_knapsack():
    from src.damage import weapon_gains
    s = spell(pa=3, max_casts=2, crit=0, lines=[Line('terre', 10, 10, 10, 10)])
    hit = weapon_attack(weapon_row(arme_pa=4, arme_crit=0, arme_lancers=2, arme_lignes='[["terre", 30, 30]]'))
    # 7 PA: spells alone 2 x 10 = 20, one hit + one spell 30 + 10 = 40, two hits need 8 PA
    assert weapon_gains([s], {500: hit}, {}, 7) == {500: pytest.approx(20)}
    assert weapon_gains([s], {500: hit}, {}, 2) == {}


def deferred_spells(breed, deferred=Deferred()):
    return {s.name: s for s in class_spells(breed, 200, deferred)}


def test_deferred_expected_hits():
    assert Deferred().hits('poison', 1) == 1
    assert Deferred().hits('poison', 3) == pytest.approx(1 + 0.9 + 0.81)
    assert Deferred(glyphe=0.25).hits('glyphe', 2) == pytest.approx(1.25)
    assert Deferred(poison=0).hits('poison', 3) == 1


def test_deferred_damage_by_hand():
    s = spell(crit=10, lines=[Line('terre', 10, 20, 15, 25, 1.9, 'poison')])
    d = spell_damage(s, {FORCE: 100, DO: 5, DOCRI: 10, CRIT: 40})
    assert d['normal'] == (25, 45)                    # one hit
    assert d['esperance'] == pytest.approx(1.9 * (0.5 * 35 + 0.5 * 55))


def test_poison_and_glyph_lines_of_class_spells():
    assert 'Arsenic' not in {s.name for s in class_spells(4, 200)}
    arsenic, = deferred_spells(4)['Arsenic'].lines
    assert (arsenic.low, arsenic.high, arsenic.crit_low, arsenic.crit_high) == (16, 18, 19, 22)
    assert arsenic.kind == 'poison' and arsenic.hits == pytest.approx(1.9)
    glyph, = deferred_spells(1)['Vallée'].lines
    assert (glyph.element, glyph.low, glyph.high, glyph.kind, glyph.hits) == ('eau', 28, 32, 'glyphe', 1.5)


def test_conditional_deferred_lines_are_left_out():
    assert len(deferred_spells(4)['Épidémie'].lines) == 1                              # spread around the target
    assert [line.kind for line in deferred_spells(8)['Sentence'].lines] == ['direct']  # ring around the target
    assert 'Chardons Ardents' not in deferred_spells(10)                               # per MP used
    assert [line.kind for line in deferred_spells(16)['Extinction'].lines if line.kind != 'direct'] == []  # portal
    assert len(deferred_spells(18)['Vertèbre'].lines) == 1                              # two versions of one poison


def test_one_elemental_glyph_per_turn():
    spells = [s for s in deferred_spells(1).values() if s.name in ('Prairie', 'Vallée', 'Terre Battue', 'Pâturage')]
    assert len(spells) == 4 and len(best_rotation(spells, {}, 12)) == 1
