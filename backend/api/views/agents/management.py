"""Agent registry endpoint: the provider and preset metadata a client reads."""

from rest_framework.response import Response

from api.utils.agent_config import get_config_registry, preset_summaries
from api.views.agents.views import AgentRuntimeAPIView, ProviderRulesJSONRenderer


class AgentRegistryView(AgentRuntimeAPIView):
    renderer_classes = [ProviderRulesJSONRenderer]

    def get(self, request):
        # Safe for Agent auth: registry metadata contains no configured hosts,
        # credential values, grants, or organisation data. Presets are public
        # provider conventions, listed so a client can name one in a request.
        return Response(
            {**get_config_registry().as_dict(), "presets": preset_summaries()}
        )
