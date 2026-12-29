from . import models


def _ke_sale_stats_amazon_post_init(env):
    env['ke.sale.channel']._ke_assign()
