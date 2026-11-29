from django.urls import path

from api.views.agents.views import (
    AgentIdentityView,
    AgentRequestCollectionView,
    AgentRequestCancelView,
    AgentRequestDetailView,
    AgentRuntimeCapabilitiesView,
    AgentRuntimeConfigView,
    AgentRuntimeContextView,
)
from api.views.agents.management import (
    AgentCollectionView,
    AgentRegistryView,
    AgentTokenCreateView,
)
from api.views.agents.events import AgentRuntimeEventsView
from api.views.agents.app_secrets import AgentAppAccessView


urlpatterns = [
    path("", AgentCollectionView.as_view(), name="agents"),
    path("identity/", AgentIdentityView.as_view(), name="agent-identity"),
    path("app-access/", AgentAppAccessView.as_view(), name="agent-app-access"),
    path("registry/", AgentRegistryView.as_view(), name="agent-registry"),
    path(
        "<str:agent_id>/tokens/",
        AgentTokenCreateView.as_view(),
        name="agent-token-create",
    ),
    path(
        "runtime/config/",
        AgentRuntimeConfigView.as_view(),
        name="agent-runtime-config",
    ),
    path(
        "runtime/context/",
        AgentRuntimeContextView.as_view(),
        name="agent-runtime-context",
    ),
    path(
        "runtime/capabilities/",
        AgentRuntimeCapabilitiesView.as_view(),
        name="agent-runtime-capabilities",
    ),
    path(
        "runtime/events/",
        AgentRuntimeEventsView.as_view(),
        name="agent-runtime-events",
    ),
    path("requests/", AgentRequestCollectionView.as_view(), name="agent-requests"),
    path(
        "requests/<str:request_id>/cancel/",
        AgentRequestCancelView.as_view(),
        name="agent-request-cancel",
    ),
    path(
        "requests/<str:request_id>/",
        AgentRequestDetailView.as_view(),
        name="agent-request-detail",
    ),
]
