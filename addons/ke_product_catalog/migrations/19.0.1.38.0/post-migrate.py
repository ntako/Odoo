import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# Attributi doppi (2026-12-01): quelli creati dall'import Amazon del 10/11 per etichetta ("Colore", "Taglia",
# "Variante") e quelli delle specifiche del 24/11 ("Colore"/Color, "Misura"/Size) o dei nomi ("Variante"/Variant).
MERGE = (('color', ('colore', 'color')), ('size', ('taglia', 'size')))


def _key(text):
    return (text or '').strip().casefold()


def _names(cr, attr_id):
    cr.execute('SELECT name FROM product_attribute WHERE id = %s', (attr_id,))
    return {_key(v) for v in (cr.fetchone()[0] or {}).values()}


def _merge(env, old, new):
    """
    Righe dell'attributo 'old' spostate su 'new' (id dei valori delle varianti invariati: stesse varianti,
    combinazioni, ordini). Valori con lo stesso nome uniti, gli altri spostati (o copiati, se servono ancora a
    righe che restano). Saltate le famiglie che hanno già 'new' o dove due valori diventerebbero uguali.
    Ritorna (righe spostate, famiglie saltate).
    """
    cr = env.cr
    cr.execute("""SELECT id, product_tmpl_id FROM product_template_attribute_line WHERE attribute_id = %s""", (old,))
    lines = dict(cr.fetchall())
    if not lines:
        return 0, 0
    cr.execute('SELECT product_tmpl_id FROM product_template_attribute_line WHERE attribute_id = %s', (new,))
    has_new = {r[0] for r in cr.fetchall()}
    cr.execute('SELECT id, name FROM product_attribute_value WHERE attribute_id = %s', (new,))
    new_by_name = {}
    for vid, name in cr.fetchall():
        for text in (name or {}).values():
            new_by_name.setdefault(_key(text), vid)
    cr.execute('SELECT id, name FROM product_attribute_value WHERE attribute_id = %s', (old,))
    old_names = {vid: (name or {}) for vid, name in cr.fetchall()}

    def target_key(vid):
        name = old_names.get(vid) or {}
        return next((k for k in (_key(t) for t in name.values()) if k in new_by_name), None) or \
            _key(name.get('en_US') or next(iter(name.values()), ''))

    # Valori usati da ogni riga (valori delle varianti + valori ammessi sulla riga).
    cr.execute("""
        SELECT attribute_line_id, product_attribute_value_id FROM product_template_attribute_value
         WHERE attribute_line_id = ANY(%(l)s)
        UNION
        SELECT product_template_attribute_line_id, product_attribute_value_id
          FROM product_attribute_value_product_template_attribute_line_rel
         WHERE product_template_attribute_line_id = ANY(%(l)s)""", {'l': list(lines)})
    used = {}
    for lid, vid in cr.fetchall():
        used.setdefault(lid, set()).add(vid)
    move, skipped = [], 0
    for lid, tid in lines.items():
        keys = [target_key(v) for v in used.get(lid, ())]
        if tid in has_new or len(keys) != len(set(keys)):
            skipped += 1
            continue
        move.append(lid)
    if not move:
        return 0, skipped
    moving_vals = set().union(*(used.get(l, set()) for l in move))
    staying_vals = set().union(*(used.get(l, set()) for l in lines if l not in move)) if skipped else set()
    Value = env['product.attribute.value'].with_context(active_test=False)
    mapping = {}
    for vid in moving_vals:
        key = target_key(vid)
        if key in new_by_name:
            mapping[vid] = new_by_name[key]
        elif vid in staying_vals:
            copy = Value.browse(vid).copy({'attribute_id': new})
            mapping[vid] = new_by_name[key] = copy.id
        else:
            cr.execute('UPDATE product_attribute_value SET attribute_id = %s WHERE id = %s', (new, vid))
            mapping[vid] = new_by_name[key] = vid
    env.flush_all()
    for vid, target in mapping.items():
        cr.execute("""UPDATE product_template_attribute_value SET attribute_id = %s, product_attribute_value_id = %s
                       WHERE attribute_line_id = ANY(%s) AND product_attribute_value_id = %s""",
                   (new, target, move, vid))
        cr.execute("""UPDATE product_attribute_value_product_template_attribute_line_rel
                         SET product_attribute_value_id = %s
                       WHERE product_template_attribute_line_id = ANY(%s) AND product_attribute_value_id = %s""",
                   (target, move, vid))
    cr.execute('UPDATE product_template_attribute_line SET attribute_id = %s WHERE id = ANY(%s)', (new, move))
    tmpl_ids = list({lines[l] for l in move})
    cr.execute("""INSERT INTO product_attribute_product_template_rel (product_attribute_id, product_template_id)
                  SELECT %s, t FROM unnest(%s::int[]) t
                   WHERE NOT EXISTS (SELECT 1 FROM product_attribute_product_template_rel r
                                      WHERE r.product_attribute_id = %s AND r.product_template_id = t)""",
               (new, tmpl_ids, new))
    cr.execute("""DELETE FROM product_attribute_product_template_rel r
                   WHERE r.product_attribute_id = %s AND r.product_template_id = ANY(%s)
                     AND NOT EXISTS (SELECT 1 FROM product_template_attribute_line l
                                      WHERE l.attribute_id = %s AND l.product_tmpl_id = r.product_template_id)""",
               (old, tmpl_ids, old))
    # Valori del vecchio attributo che non servono più a niente, poi l'attributo se è vuoto.
    cr.execute("""DELETE FROM product_attribute_value v WHERE v.attribute_id = %s
                     AND NOT EXISTS (SELECT 1 FROM product_template_attribute_value p WHERE p.product_attribute_value_id = v.id)
                     AND NOT EXISTS (SELECT 1 FROM product_attribute_value_product_template_attribute_line_rel r
                                      WHERE r.product_attribute_value_id = v.id)
                     AND NOT EXISTS (SELECT 1 FROM update_product_attribute_value u WHERE u.attribute_value_id = v.id)""",
               (old,))
    cr.execute("""DELETE FROM product_attribute a WHERE a.id = %s
                     AND NOT EXISTS (SELECT 1 FROM product_template_attribute_line l WHERE l.attribute_id = a.id)
                     AND NOT EXISTS (SELECT 1 FROM product_attribute_value v WHERE v.attribute_id = a.id)""", (old,))
    return len(move), skipped


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Tmpl = env['product.template']
    report = []
    for code, names in MERGE:
        new = Tmpl._ke_spec_attribute(code)
        env.flush_all()
        cr.execute("""SELECT id FROM product_attribute WHERE id != %s AND create_variant = 'always'
                         AND COALESCE(ke_spec_code, '') = '' ORDER BY id""", (new.id,))
        for (old,) in cr.fetchall():
            if _names(cr, old) & set(names):
                moved, skipped = _merge(env, old, new.id)
                report.append(f'{code}: attributo {old} -> {new.id}, righe {moved}, famiglie saltate {skipped}')
        env.invalidate_all()
        new._ke_sort_values()
    # Variante: una sola (la più vecchia), con i nomi di VARIANT_LABELS.
    cr.execute("""SELECT id FROM product_attribute WHERE create_variant = 'always' AND COALESCE(ke_spec_code, '') = ''
                  ORDER BY id""")
    variants = [r[0] for r in cr.fetchall() if _names(cr, r[0]) & {'variante', 'variant'}]
    if variants:
        keep = variants[0]
        for old in variants[1:]:
            moved, skipped = _merge(env, old, keep)
            report.append(f'variante: attributo {old} -> {keep}, righe {moved}, famiglie saltate {skipped}')
        env.invalidate_all()
        from odoo.addons.ke_product_catalog.models.product_family_names import VARIANT_LABELS
        attr = env['product.attribute'].browse(keep)
        Tmpl._ke_write_translations(attr, {l: VARIANT_LABELS.get(l) for l in Tmpl._ke_name_langs()}
                                    | {'en_US': 'Variant'})
    env.invalidate_all()
    env.registry.clear_cache()
    for line in report:
        _logger.info('Attributi doppi uniti: %s', line)
