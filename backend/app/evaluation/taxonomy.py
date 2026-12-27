"""Versioned root-cause identity taxonomy for data-pipeline reliability."""

from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT_CAUSE_TAXONOMY_VERSION = "pipeline-root-causes-v1"


class RootCauseDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    root_cause_id: str = Field(pattern=r"^[a-z][a-z0-9_]{2,99}$")
    category: str
    label: str
    description: str
    approved_equivalent_ids: tuple[str, ...] = ()


class RootCauseTaxonomy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str
    causes: tuple[RootCauseDefinition, ...]

    @model_validator(mode="after")
    def valid_unique_causes(self) -> "RootCauseTaxonomy":
        ids = [cause.root_cause_id for cause in self.causes]
        if len(ids) != len(set(ids)):
            raise ValueError("root cause taxonomy IDs must be unique")
        known = set(ids)
        for cause in self.causes:
            missing = set(cause.approved_equivalent_ids) - known
            if missing:
                raise ValueError(
                    f"{cause.root_cause_id} has unknown approved equivalents: "
                    f"{', '.join(sorted(missing))}"
                )
        return self

    def by_id(self) -> dict[str, RootCauseDefinition]:
        return {cause.root_cause_id: cause for cause in self.causes}

    def approved_equivalents(self, root_cause_id: str) -> frozenset[str]:
        causes = self.by_id()
        cause = causes.get(root_cause_id)
        if cause is None:
            return frozenset()
        related = {root_cause_id, *cause.approved_equivalent_ids}
        for candidate in self.causes:
            if root_cause_id in candidate.approved_equivalent_ids:
                related.add(candidate.root_cause_id)
        return frozenset(related)

    def resolve_legacy(self, value: str | None) -> str | None:
        """Resolve only exact stable IDs or labels for older prediction files."""
        if value is None:
            return None
        for cause in self.causes:
            if value == cause.root_cause_id or value == cause.label:
                return cause.root_cause_id
        return None


DEFAULT_ROOT_CAUSE_TAXONOMY = RootCauseTaxonomy(
    version=ROOT_CAUSE_TAXONOMY_VERSION,
    causes=(
        RootCauseDefinition(
            root_cause_id="source_column_removed",
            category="schema_drift",
            label="Required source column removed",
            description="A source schema change removed a column required by a downstream task.",
            approved_equivalent_ids=("required_source_column_dropped",),
        ),
        RootCauseDefinition(
            root_cause_id="required_source_column_dropped",
            category="schema_drift",
            label="Required source column dropped",
            description="A source schema change dropped a column required by a downstream task.",
            approved_equivalent_ids=("source_column_removed",),
        ),
        RootCauseDefinition(
            root_cause_id="source_partition_absent",
            category="missing_upstream_data",
            label="Expected source partition absent",
            description="The upstream producer did not publish the required source partition.",
        ),
        RootCauseDefinition(
            root_cause_id="warehouse_select_privilege_revoked",
            category="permission_failure",
            label="Warehouse read privilege revoked",
            description=(
                "The configured warehouse principal lacks SELECT access to a required relation."
            ),
        ),
        RootCauseDefinition(
            root_cause_id="warehouse_connection_refused",
            category="database_connectivity",
            label="Warehouse connection refused",
            description=(
                "The pipeline could not establish a connection to its configured warehouse."
            ),
        ),
        RootCauseDefinition(
            root_cause_id="worker_memory_limit_exceeded",
            category="resource_exhaustion",
            label="Worker memory limit exceeded",
            description="The task exceeded its worker memory allocation and was terminated.",
        ),
        RootCauseDefinition(
            root_cause_id="required_dimension_refresh_failed",
            category="dependency_failure",
            label="Required dimension refresh failed",
            description=(
                "A required upstream dimension refresh failed before its dependent task ran."
            ),
        ),
        RootCauseDefinition(
            root_cause_id="invalid_event_timestamp",
            category="malformed_input",
            label="Malformed event timestamp",
            description="An input record contains a timestamp that cannot be parsed by the task.",
        ),
        RootCauseDefinition(
            root_cause_id="attribution_export_read_timeout",
            category="upstream_timeout",
            label="Attribution export read timeout",
            description=(
                "The upstream attribution export did not respond within the "
                "configured read timeout."
            ),
        ),
        RootCauseDefinition(
            root_cause_id="unsupported_currency_code",
            category="data_contract_violation",
            label="Unsupported currency code",
            description="Input currency values violate the accepted data contract.",
        ),
        RootCauseDefinition(
            root_cause_id="invalid_schedule_expression",
            category="configuration_error",
            label="Invalid schedule expression",
            description="The pipeline schedule configuration does not match the expected syntax.",
        ),
    ),
)
