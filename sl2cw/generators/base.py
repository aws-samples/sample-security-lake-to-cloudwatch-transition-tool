"""IaCGenerator abstract base class."""

from __future__ import annotations

from abc import ABC, abstractmethod

from sl2cw.planning.models import IaCFile, GenerationPlan


class IaCGenerator(ABC):
    @abstractmethod
    def generate_telemetry_enablement(self, plan: GenerationPlan) -> IaCFile: ...

    @abstractmethod
    def generate_centralization_rules(self, plan: GenerationPlan) -> IaCFile: ...

    @abstractmethod
    def generate_ocsf_transformers(self, plan: GenerationPlan) -> IaCFile | None: ...

    @abstractmethod
    def generate_s3_tables_query_access(self, plan: GenerationPlan) -> IaCFile | None: ...

    @abstractmethod
    def generate_subscription_filters(self, plan: GenerationPlan) -> IaCFile | None: ...

    def generate_all(self, plan: GenerationPlan) -> list[IaCFile]:
        """Call all generator methods and return non-None results."""
        results = [
            self.generate_telemetry_enablement(plan),
            self.generate_centralization_rules(plan),
            self.generate_ocsf_transformers(plan),
            self.generate_s3_tables_query_access(plan),
            self.generate_subscription_filters(plan),
        ]
        return [f for f in results if f is not None]
