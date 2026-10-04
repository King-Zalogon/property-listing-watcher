"""Regression: a superuser can reach every registered admin model."""
import pytest
from django.contrib import admin


@pytest.mark.django_db
def test_all_admin_models_reachable(admin_client):
    assert admin_client.get("/admin/").status_code == 200
    for model in admin.site._registry:
        url = f"/admin/{model._meta.app_label}/{model._meta.model_name}/"
        assert admin_client.get(url).status_code == 200, url
