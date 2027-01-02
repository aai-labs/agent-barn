import { z } from "zod";

import { ResourceLimitsSchema } from "@/features/resource-usage/schemas";

export const SourceStateSchema = z.enum(["available", "forbidden", "unavailable", "not_configured"]);
export type SourceState = z.infer<typeof SourceStateSchema>;

export const EnvironmentSourceSchema = z.enum([
  "pods",
  "deployments",
  "stateful_sets",
  "replica_sets",
  "volume_claims",
  "services",
  "cron_jobs",
  "jobs",
  "resource_quotas",
  "events",
  "prometheus",
  "kubelet",
  "garage",
]);
export type EnvironmentSource = z.infer<typeof EnvironmentSourceSchema>;

export const HealthLevelSchema = z.enum(["ok", "warning", "critical", "unknown"]);
export type HealthLevel = z.infer<typeof HealthLevelSchema>;

/**
 * An Agent a cluster resource belongs to, named from the database. With no live Agent
 * behind the id (an orphaned volume, say), only the id is known.
 */
export const AgentRefSchema = z.object({
  agentId: z.string().uuid(),
  agentName: z.string().nullable().default(null),
  organizationId: z.string().uuid().nullable().default(null),
  organizationName: z.string().nullable().default(null),
  status: z.string().nullable().default(null),
});
export type AgentRef = z.infer<typeof AgentRefSchema>;

export const CoreServiceSchema = z.object({
  name: z.string(),
  kind: z.string(),
  desiredReplicas: z.number().int(),
  readyReplicas: z.number().int(),
  level: HealthLevelSchema,
  /** The commit the service's image was built from. Deployments only. */
  buildSha: z.string().nullable().default(null),
  rollout: z.enum(["complete", "in_progress", "stuck"]).nullable().default(null),
  /** When the last rollout finished. Null while one is under way or stuck. */
  rolledOutAt: z.string().nullable().default(null),
});
export type CoreService = z.infer<typeof CoreServiceSchema>;

/** The build the platform runs: the one rolled out most recently. */
export const DeployedVersionSchema = z.object({
  buildSha: z.string(),
  rolledOutAt: z.string().nullable().default(null),
  mixed: z.boolean().default(false),
  /** The services on another build. */
  behind: z.array(z.string()).default([]),
});
export type DeployedVersion = z.infer<typeof DeployedVersionSchema>;

export const CronJobSchema = z.object({
  name: z.string(),
  schedule: z.string().nullable().default(null),
  state: z.enum(["ok", "failing", "stalled", "suspended"]),
  running: z.boolean().default(false),
  lastScheduledAt: z.string().nullable().default(null),
  lastSuccessfulAt: z.string().nullable().default(null),
  lastFailedAt: z.string().nullable().default(null),
});
export type CronJob = z.infer<typeof CronJobSchema>;

export const StorageRefusalSchema = z.enum(["not_configured", "unavailable", "agent_full", "garage_full"]);
export type StorageRefusal = z.infer<typeof StorageRefusalSchema>;

export const ScheduledBackupsSchema = z.object({
  enabled: z.boolean().default(false),
  intervalMinutes: z.number().int().default(0),
  failureWindowHours: z.number().int().default(24),
  /** Running agents: the ones the schedule backs up. */
  runningAgents: z.number().int().default(0),
  /** How many agents fail or are overdue. The lists name only the worst few. */
  failedTotal: z.number().int().default(0),
  overdueTotal: z.number().int().default(0),
  /** Neither failing nor overdue yet, but storage would refuse the backup they are due. */
  heldUpTotal: z.number().int().default(0),
  /** Across all three, the agents whose next backup restore point storage would refuse. */
  storageRefusedTotal: z.number().int().default(0),
  /** Most failures first. An agent is named in one list only: the first it belongs in. */
  failed: z
    .array(
      z.object({
        agent: AgentRefSchema,
        failures: z.number().int(),
        lastFailedAt: z.string(),
        /** Why storage would refuse its next backup now. Null when it would not. */
        storageRefusal: StorageRefusalSchema.nullable().default(null),
      }),
    )
    .default([]),
  /** Running agents with no successful scheduled backup for two intervals or more. */
  overdue: z
    .array(
      z.object({
        agent: AgentRefSchema,
        lastBackupAt: z.string().nullable().default(null),
        /** Why storage would refuse its next backup now. Null when it would not. */
        storageRefusal: StorageRefusalSchema.nullable().default(null),
      }),
    )
    .default([]),
  /** Running agents due a backup that storage would refuse now. */
  heldUp: z
    .array(
      z.object({
        agent: AgentRefSchema,
        lastBackupAt: z.string().nullable().default(null),
        storageRefusal: StorageRefusalSchema,
      }),
    )
    .default([]),
});
export type ScheduledBackups = z.infer<typeof ScheduledBackupsSchema>;

/** A running or stopped agent no one has written to in `idleAfterDays`: a cleanup candidate. */
export const IdleAgentSchema = z.object({
  agent: AgentRefSchema,
  lastUserMessageAt: z.string().nullable().default(null),
  lastCallAt: z.string().nullable().default(null),
  holdsPod: z.boolean().nullable().default(null),
  volumeClaims: z.number().int().nullable().default(null),
  requestedBytes: z.number().nullable().default(null),
  restorePoints: z.number().int().default(0),
  restorePointBytes: z.number().default(0),
});
export type IdleAgent = z.infer<typeof IdleAgentSchema>;

export const FiringAlertSchema = z.object({
  name: z.string(),
  severity: z.string().nullable().default(null),
  agent: AgentRefSchema.nullable().default(null),
});
export type FiringAlert = z.infer<typeof FiringAlertSchema>;

export const CapacityLevelSchema = z.enum(["ok", "warning", "critical", "ceiling_out_of_date", "unknown"]);
export type CapacityLevel = z.infer<typeof CapacityLevelSchema>;

export const CapacityLineSchema = z.object({
  /** Named as the quota names it: `requests.storage`, `pods`, `limits.memory`, ... */
  resource: z.string(),
  unit: z.enum(["bytes", "cores", "count"]),
  /** `quota` is the cluster's own figure; `entered` is a ceiling an administrator typed in. */
  source: z.enum(["quota", "entered"]),
  /** Null when it could not be read: unknown, not zero. */
  used: z.number().nullable().default(null),
  hard: z.number().nullable().default(null),
  ratio: z.number().nullable().default(null),
  /** The highest `used` over the last `peakWindowHours`, for CPU, memory and pods. Null when unknown. */
  peak: z.number().nullable().default(null),
  peakRatio: z.number().nullable().default(null),
  level: CapacityLevelSchema,
});
export type CapacityLine = z.infer<typeof CapacityLineSchema>;

export const VolumeGroupSchema = z.enum([
  "infrastructure",
  "active_agents",
  "stopped_agents",
  "restore_points",
  "orphaned",
]);
export type VolumeGroup = z.infer<typeof VolumeGroupSchema>;

export const VolumeUsageLevelSchema = z.enum(["ok", "warning", "critical", "not_measured"]);
export type VolumeUsageLevel = z.infer<typeof VolumeUsageLevelSchema>;

export const NotMeasuredReasonSchema = z.enum(["not_mounted", "size_not_enforced", "no_reading"]);
export type NotMeasuredReason = z.infer<typeof NotMeasuredReasonSchema>;

/** How full one claim's volume is, as its storage reports it. Figures are null when not measured. */
export const VolumeUsageSchema = z.object({
  name: z.string(),
  group: VolumeGroupSchema,
  agent: AgentRefSchema.nullable().default(null),
  requestedBytes: z.number().nullable().default(null),
  sizeBytes: z.number().nullable().default(null),
  usedBytes: z.number().nullable().default(null),
  availableBytes: z.number().nullable().default(null),
  /** Used over used plus available, as `df` shows it. */
  usedRatio: z.number().nullable().default(null),
  level: VolumeUsageLevelSchema,
  notMeasured: NotMeasuredReasonSchema.nullable().default(null),
  /** Set when the figures are the last a stopped agent reported, not a reading of now. */
  lastMeasuredAt: z.string().nullable().default(null),
});
export type VolumeUsage = z.infer<typeof VolumeUsageSchema>;

export const VolumeAllocationSchema = z.object({
  totalClaims: z.number().int().default(0),
  totalRequestedBytes: z.number().default(0),
  groups: z
    .array(z.object({ group: VolumeGroupSchema, claims: z.number().int(), requestedBytes: z.number() }))
    .default([]),
  /** Only the claims that are not Bound. A Bound orphan is listed with the leftover objects. */
  attention: z
    .array(
      z.object({
        name: z.string(),
        group: VolumeGroupSchema,
        phase: z.string().nullable().default(null),
        requestedBytes: z.number().nullable().default(null),
        agent: AgentRefSchema.nullable().default(null),
        createdAt: z.string().nullable().default(null),
      }),
    )
    .default([]),
  /** Every claim's fill, fullest first and those not measured last. */
  usage: z.array(VolumeUsageSchema).default([]),
});
export type VolumeAllocation = z.infer<typeof VolumeAllocationSchema>;

/** Garage's disk (its fullest node), which holds agent artifacts and restore point archives. */
export const GarageStorageSchema = z.object({
  /** Where new restore point archives go. */
  restorePointStorage: z.enum(["pvc", "garage"]),
  totalBytes: z.number().nullable().default(null),
  availableBytes: z.number().nullable().default(null),
  usedBytes: z.number().nullable().default(null),
  ratio: z.number().nullable().default(null),
  /** Captures into Garage are refused once it would keep less than this free. */
  minFreeBytes: z.number().default(0),
  restorePoints: z.number().int().default(0),
  restorePointBytes: z.number().default(0),
  /** Whether restore points still on a volume are being moved into Garage. */
  transferEnabled: z.boolean().default(false),
  restorePointsOnVolumes: z.number().int().default(0),
  restorePointsMoving: z.number().int().default(0),
  /** Moves that stopped after their last allowed attempt; an operator has to look. */
  transfersStopped: z.number().int().default(0),
  /** Moved restore points whose old volume is kept for the grace period. */
  oldVolumesKept: z.number().int().default(0),
  level: CapacityLevelSchema,
});
export type GarageStorage = z.infer<typeof GarageStorageSchema>;

export const PodIssueSchema = z.object({
  podName: z.string(),
  workloadName: z.string().nullable().default(null),
  kind: z.enum(["agent", "restore_point", "infrastructure"]),
  agent: AgentRefSchema.nullable().default(null),
  phase: z.string().nullable().default(null),
  ready: z.boolean(),
  unschedulable: z.boolean().default(false),
  /** Since the pod was created. Never reset, so a high count may be old news. */
  restartCount: z.number().int().default(0),
  /** Within the last `restartWindowDays`. Null when the restart history could not be read. */
  restartsInWindow: z.number().int().nullable().default(null),
  repeatedlyRestarting: z.boolean().default(false),
  /** A container ran out of memory within the last `restartWindowDays`. */
  oomKilled: z.boolean().default(false),
  waitingReason: z.string().nullable().default(null),
  terminationReason: z.string().nullable().default(null),
  lastRestartAt: z.string().nullable().default(null),
  createdAt: z.string().nullable().default(null),
});
export type PodIssue = z.infer<typeof PodIssueSchema>;

export const UnhealthyRuntimeSchema = z.object({
  agent: AgentRefSchema,
  podReady: z.boolean().nullable().default(null),
  /** False: never connected since the pod started. True: lost a connection it had. */
  everConnected: z.boolean().nullable().default(null),
});
export type UnhealthyRuntime = z.infer<typeof UnhealthyRuntimeSchema>;

export const FailedAgentSchema = z.object({
  agent: AgentRefSchema,
  code: z.string().nullable().default(null),
  summary: z.string().nullable().default(null),
  detail: z.string().nullable().default(null),
  updatedAt: z.string(),
});
export type FailedAgent = z.infer<typeof FailedAgentSchema>;

export const WarningEventSchema = z.object({
  reason: z.string(),
  objectKind: z.string().nullable().default(null),
  objectName: z.string().nullable().default(null),
  agent: AgentRefSchema.nullable().default(null),
  count: z.number().int().default(1),
  lastSeen: z.string().nullable().default(null),
  explanation: z.string(),
  detail: z.string().nullable().default(null),
});
export type WarningEvent = z.infer<typeof WarningEventSchema>;

export const HealthSectionSchema = z.enum(["agents", "workloads", "storage"]);
export type HealthSection = z.infer<typeof HealthSectionSchema>;

/** What every part of the page says about itself. `sources` lists only what that part read. */
const SectionHeadSchema = z.object({
  observedAt: z.string(),
  namespace: z.string(),
  sources: z.array(z.object({ source: EnvironmentSourceSchema, state: SourceStateSchema })).default([]),
});
export type SectionHead = z.infer<typeof SectionHeadSchema>;

/** Whether the environment is healthy: the worst of every part, so it has its own, slower request. */
export const EnvironmentStatusSchema = SectionHeadSchema.extend({
  level: HealthLevelSchema,
  /** The other parts that hold something behind the level. */
  attention: z.array(HealthSectionSchema).default([]),
});
export type EnvironmentStatus = z.infer<typeof EnvironmentStatusSchema>;

export const EnvironmentHealthSchema = SectionHeadSchema.extend({
  peakWindowHours: z.number().int().default(24),
  deployed: DeployedVersionSchema.nullable().default(null),
  ceilings: ResourceLimitsSchema,
  services: z.array(CoreServiceSchema).default([]),
  alerts: z.array(FiringAlertSchema).default([]),
  capacity: z.array(CapacityLineSchema).default([]),
});
export type EnvironmentHealth = z.infer<typeof EnvironmentHealthSchema>;

// The lists below carry at most a hundred rows, worst first; `totals` says how many there are.

export const AgentsHealthSchema = SectionHeadSchema.extend({
  unhealthyRuntimes: z.array(UnhealthyRuntimeSchema).default([]),
  failedAgents: z.array(FailedAgentSchema).default([]),
  backups: ScheduledBackupsSchema,
  idleAgents: z.array(IdleAgentSchema).default([]),
  idleAfterDays: z.number().int().default(14),
  totals: z.object({
    failedAgents: z.number().int().default(0),
    unhealthyRuntimes: z.number().int().default(0),
    idleAgents: z.number().int().default(0),
  }),
});
export type AgentsHealth = z.infer<typeof AgentsHealthSchema>;

export const WorkloadsHealthSchema = SectionHeadSchema.extend({
  restartWindowDays: z.number().int().default(7),
  workloads: z.object({
    podsTotal: z.number().int().default(0),
    podsReady: z.number().int().default(0),
    issues: z.array(PodIssueSchema).default([]),
  }),
  cronJobs: z.array(CronJobSchema).default([]),
  /** The job engine's own dashboard, where the platform's jobs and runs are; null where the environment gives it no address. */
  jobEngineDashboardUrl: z.string().nullable().default(null),
  events: z.array(WarningEventSchema).default([]),
  totals: z.object({ podIssues: z.number().int().default(0), events: z.number().int().default(0) }),
});
export type WorkloadsHealth = z.infer<typeof WorkloadsHealthSchema>;

export const LeftoverVerdictSchema = z.enum(["leftover", "no_proof"]);
export type LeftoverVerdict = z.infer<typeof LeftoverVerdictSchema>;

export const LeftoverKindSchema = z.enum(["deployment", "service", "volume", "config_map", "secret"]);
export type LeftoverKind = z.infer<typeof LeftoverKindSchema>;

/** A deleted agent's objects still in the namespace. Only its id is known: it is not live. */
export const LeftoverAgentSchema = z.object({
  agentId: z.string().uuid(),
  verdict: LeftoverVerdictSchema,
  kinds: z.array(LeftoverKindSchema).default([]),
});
export type LeftoverAgent = z.infer<typeof LeftoverAgentSchema>;

/**
 * Deleted agents' objects, leftovers first. Deployments, Services and volumes are judged on each
 * load; ConfigMaps and Secrets are as the last leftover report found them, at `reportedAt`.
 */
export const LeftoversSchema = z.object({
  reportedAt: z.string().nullable().default(null),
  agents: z.array(LeftoverAgentSchema).default([]),
});
export type Leftovers = z.infer<typeof LeftoversSchema>;

export const StorageHealthSchema = SectionHeadSchema.extend({
  volumes: VolumeAllocationSchema,
  garage: GarageStorageSchema.nullable().default(null),
  leftovers: LeftoversSchema.default({ reportedAt: null, agents: [] }),
  totals: z.object({
    volumeClaims: z.number().int().default(0),
    volumeUsage: z.number().int().default(0),
    leftovers: z.number().int().default(0),
  }),
});
export type StorageHealth = z.infer<typeof StorageHealthSchema>;
