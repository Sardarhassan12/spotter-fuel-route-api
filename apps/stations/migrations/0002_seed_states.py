from django.db import migrations

from apps.stations.states import STATES


def seed_states(apps, schema_editor):
    State = apps.get_model("stations", "State")
    for info in STATES:
        State.objects.update_or_create(
            code=info.code,
            defaults={
                "name": info.name,
                "country": info.country,
                "fips": info.fips,
                "in_scope": info.in_scope,
            },
        )


def unseed_states(apps, schema_editor):
    apps.get_model("stations", "State").objects.filter(
        code__in=[info.code for info in STATES]
    ).delete()


class Migration(migrations.Migration):
    dependencies = [("stations", "0001_initial")]

    operations = [migrations.RunPython(seed_states, unseed_states)]
