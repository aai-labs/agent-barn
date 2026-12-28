"""Bounded operator-only cleanup: one pass of the `artifact-purge` job (`api/jobs_app.py`)."""

from api.core.utils import create_injector
from api.domains.artifacts.provisioning import ArtifactBucketProvisioner
from api.domains.artifacts.service import ArtifactService


def main() -> None:
    injector = create_injector()
    print(f"Purged {injector.get(ArtifactService).purge()} artifacts", flush=True)
    injector.get(ArtifactBucketProvisioner).run()


if __name__ == "__main__":
    main()
