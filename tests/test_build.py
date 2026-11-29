import json

import pytest

from src.build import BuildRequest, build, element_spells, parse_args, resolve_weapon
from src.optimizer import load_data


def test_feca_element_groups():
    groups = element_spells(1, 200)
    assert set(groups) == {'terre', 'feu', 'eau', 'air', 'multi'}
    assert {s.name for s in groups['terre']} >= {'Retour du Bâton', 'Torpeur'}


def test_build_top_two_diverse_builds():
    report = build(BuildRequest('feca', elements=['terre'], top=2, diversite=3), parallel=False)
    json.dumps(report)                                  # serializable for the web interface
    first, second = report['builds']
    assert first['degats_par_tour'] >= second['degats_par_tour'] > 0
    assert len({i['id'] for i in first['items']} - {i['id'] for i in second['items']}) >= 3
    assert first['conditions_ok'] and second['conditions_ok']
    assert first['stats']['PA'] >= 11 and first['stats']['PM'] >= 6
    assert any(s['lancers'] for s in first['sorts'])


def test_weapon_options_parsed():
    request, _ = parse_args(['cra', '--sans-arme', '--arme', 'arc volkorne'])
    assert request.coups_arme is False and request.arme == 'arc volkorne'
    request, _ = parse_args(['cra'])
    assert request.coups_arme is True and request.arme is None


def test_unknown_weapon_refused(capsys):
    with pytest.raises(SystemExit):
        parse_args(['cra', '--arme', 'Arc Imaginaire'])
    assert 'Arme inconnue : Arc Imaginaire' in capsys.readouterr().err


def test_resolve_weapon_by_name_or_id():
    items_df, _ = load_data()
    weapon = resolve_weapon('ARC VOLKORNE', items_df)
    assert resolve_weapon(str(weapon), items_df) == weapon
    hat = int(items_df[items_df['type'] == 16]['id'].iloc[0])
    with pytest.raises(ValueError, match="Aucune arme"):
        resolve_weapon(str(hat), items_df)


def test_forced_weapon_in_stuff_and_report():
    report = build(BuildRequest('cra', elements=['terre'], arme='Marteau Phossile'), parallel=False)
    best = report['builds'][0]
    assert 'Marteau Phossile' in {i['nom'] for i in best['items']}
    hit = next(s for s in best['sorts'] if s['arme'])
    assert hit['nom'] == 'Marteau Phossile' and hit['pa'] == 4
    assert best['degats_arme'] == pytest.approx(hit['lancers'] * hit['esperance'], abs=1)


def test_without_weapon_hits_no_weapon_in_rotation():
    report = build(BuildRequest('cra', elements=['terre'], coups_arme=False), parallel=False)
    best = report['builds'][0]
    assert not any(s['arme'] for s in best['sorts']) and best['degats_arme'] == 0


def test_deferred_options_parsed():
    request, _ = parse_args(['sram', '--sans-differes', '--proba-poison', '0.7', '--proba-glyphe', '1'])
    assert (request.differes, request.proba_poison, request.proba_glyphe) == (False, 0.7, 1.0)
    request, _ = parse_args(['sram'])
    assert (request.differes, request.proba_poison, request.proba_glyphe) == (True, 0.9, 0.5)
    for bad in ('1.5', '-0.1', 'nan', 'x'):
        with pytest.raises(SystemExit):
            parse_args(['sram', f'--proba-poison={bad}'])


def test_deferred_damage_in_report():
    request = dict(elements=['air'], coups_arme=False)
    with_deferred = build(BuildRequest('sram', **request), parallel=False)['builds'][0]
    without = build(BuildRequest('sram', differes=False, **request), parallel=False)['builds'][0]
    assert with_deferred['degats_par_tour'] > without['degats_par_tour']
    assert with_deferred['degats_par_tour'] >= with_deferred['degats_differes'] > 0
    assert without['degats_differes'] == 0 and not any(s['differe'] for s in without['sorts'])
