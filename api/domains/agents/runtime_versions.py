"""Bump the affected runtime(s) when platform configuration changes at pod start.

Image references are compared separately. See docs/architecture/runtime-and-deployment.md.
"""

from api.domains.agents.models import AgentType

CONFIG_VERSIONS = {
    AgentType.OPENCLAW: 1,
    AgentType.HERMES: 1,
}
