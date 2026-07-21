# Originally generated as 0011_listing_seen (Prompt #20). Renumbered to 0012
# and repointed onto 0011_recompute_address_block_key (Prompt #21) to resolve a
# leaf-migration collision: both #20 and #21 branched a "0011" off 0010 and were
# merged independently, leaving two conflicting leaf nodes (Prompt #22 fix).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('watcher', '0011_recompute_address_block_key'),
    ]

    operations = [
        migrations.AddField(
            model_name='listing',
            name='seen',
            field=models.BooleanField(default=False),
        ),
    ]
