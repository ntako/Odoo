from . import models
from . import wizard


def _ke_sale_stats_post_init(env):
    """Canale ai team esistenti e magazzini di vendita dei canali (vedi ke.sale.channel._ke_assign)."""
    env['ke.sale.channel']._ke_assign()
