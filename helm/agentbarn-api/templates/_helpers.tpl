{{- define "agentbarn-api.selectorLabels" -}}
app.kubernetes.io/name: agentbarn-api
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "agentbarn-api.labels" -}}
{{ include "agentbarn-api.selectorLabels" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{/*
What every process that starts or trims restore point Jobs needs: the API deployment,
the reconciliation CronJob and the scheduled snapshot CronJob. The schedule interval is
always rendered, since 0 (schedule off) is a value an `if` would drop.
*/}}
{{- define "agentbarn-api.restorePointEnv" -}}
{{- if .Values.storageClass }}
- name: STORAGE_CLASS
  value: "{{ .Values.storageClass }}"
{{- end }}
- name: STORAGE_ENFORCES_SIZE
  value: "{{ .Values.storageEnforcesSize }}"
- name: AGENT_IMAGE_PULL_SECRET
  value: "{{ .Values.agentImagePullSecret }}"
- name: API_IMAGE
  value: "{{ .Values.registryPrefix }}/{{ .Values.image.repository }}:{{ required "image.tag is required" .Values.image.tag }}"
{{- if .Values.restorePoints.size }}
- name: RESTORE_POINT_SIZE
  value: "{{ .Values.restorePoints.size }}"
{{- end }}
{{- if .Values.restorePoints.maxPerAgent }}
- name: RESTORE_POINT_MAX_PER_AGENT
  value: "{{ .Values.restorePoints.maxPerAgent }}"
{{- end }}
{{- if .Values.restorePoints.captureTimeoutSeconds }}
- name: RESTORE_POINT_CAPTURE_TIMEOUT_SECONDS
  value: "{{ .Values.restorePoints.captureTimeoutSeconds }}"
{{- end }}
{{- if .Values.restorePoints.restoreTimeoutSeconds }}
- name: RESTORE_POINT_RESTORE_TIMEOUT_SECONDS
  value: "{{ .Values.restorePoints.restoreTimeoutSeconds }}"
{{- end }}
- name: RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES
  value: {{ .Values.restorePoints.schedule.intervalMinutes | quote }}
{{- if .Values.restorePoints.schedule.maxPerAgent }}
- name: RESTORE_POINT_SCHEDULED_MAX_PER_AGENT
  value: "{{ .Values.restorePoints.schedule.maxPerAgent }}"
{{- end }}
{{- if .Values.restorePoints.schedule.maxConcurrent }}
- name: RESTORE_POINT_SCHEDULE_MAX_CONCURRENT
  value: "{{ .Values.restorePoints.schedule.maxConcurrent }}"
{{- end }}
- name: RESTORE_POINT_STORAGE
  value: {{ .Values.restorePoints.storage | default "pvc" | quote }}
{{- /* int64: Helm reads an unquoted byte count in a values file as a float and would render
       2.147483648e+11. Compared as text, so a reserve of 0 is passed on instead of read as unset. */}}
{{- if .Values.restorePoints.maxBytesPerAgent }}
- name: RESTORE_POINT_MAX_BYTES_PER_AGENT
  value: {{ .Values.restorePoints.maxBytesPerAgent | int64 | quote }}
{{- end }}
{{- if not (has (toString .Values.restorePoints.garageMinFreeBytes) (list "" "<nil>")) }}
- name: RESTORE_POINT_GARAGE_MIN_FREE_BYTES
  value: {{ .Values.restorePoints.garageMinFreeBytes | int64 | quote }}
{{- end }}
{{- if .Values.restorePoints.s3JobEndpointUrl }}
- name: RESTORE_POINT_S3_JOB_ENDPOINT_URL
  value: "{{ .Values.restorePoints.s3JobEndpointUrl }}"
{{- end }}
- name: RESTORE_POINT_TRANSFER_ENABLED
  value: {{ .Values.restorePoints.transfer.enabled | default false | quote }}
- name: RESTORE_POINT_TRANSFER_MAX_CONCURRENT
  value: {{ .Values.restorePoints.transfer.maxConcurrent | default 1 | quote }}
- name: RESTORE_POINT_TRANSFER_MAX_ATTEMPTS
  value: {{ .Values.restorePoints.transfer.maxAttempts | default 5 | quote }}
{{- if not (has (toString .Values.restorePoints.transfer.pvcGraceDays) (list "" "<nil>")) }}
- name: RESTORE_POINT_TRANSFER_PVC_GRACE_DAYS
  value: {{ .Values.restorePoints.transfer.pvcGraceDays | quote }}
{{- end }}
{{- end }}

{{/*
What starting an Agent needs, since that builds the Agent's workload from these settings. The
event worker takes only this: its handlers restart Agents (a Bot's quarantine restarts its Parent
Agent) but hold no Garage management token and no memory settings key.
*/}}
{{- define "agentbarn-api.agentStartEnvFrom" -}}
- secretRef:
    name: {{ .Values.secretName }}
{{- if .Values.artifacts.existingSecret }}
- secretRef:
    name: {{ .Values.artifacts.existingSecret }}
{{- end }}
- secretRef:
    name: {{ .Values.litellmApiKeySecretName }}
{{- end }}

{{/*
The API's own environment: the Agent start settings, plus the Garage management token and the
memory settings key. The API deployment and the jobs worker, which starts Agents again, take it.
*/}}
{{- define "agentbarn-api.apiEnvFrom" -}}
{{ include "agentbarn-api.agentStartEnvFrom" . }}
{{- if .Values.artifacts.existingSecret }}
- secretRef:
    name: {{ .Values.artifacts.provisionerSecret | required "artifacts.provisionerSecret is required for API provisioning" }}
{{- end }}
{{- end }}

{{- define "agentbarn-api.apiEnv" -}}
{{- if .Values.memory.enabled }}
- name: MEMORY_RUNTIME_SERVICE_KEY
  valueFrom:
    secretKeyRef:
      name: {{ .Values.memory.hindsightSecretName }}
      key: AGENTBARN_MEMORY_SETTINGS_KEY
{{- end }}
{{ include "agentbarn-api.agentStartEnv" . }}
{{- end }}

{{- define "agentbarn-api.agentStartEnv" -}}
# The namespace this release runs in — the API creates agent
# workloads (Deployments/Services/PVCs/Secrets) here. Without it the
# app falls back to its hardcoded "agent-farm" default, so a staging
# pod would spawn agents into the prod namespace.
- name: K8S_NAMESPACE
  value: {{ .Release.Namespace }}
- name: K8S_KUBECONFIG_PATH
  value: /etc/kubeconfig/kubeconfig
- name: OPENCLAW_IMAGE
  value: "{{ .Values.registryPrefix }}/{{ .Values.openclawImage.repository }}:{{ .Values.openclawImage.tag }}"
- name: HERMES_IMAGE
  value: "{{ .Values.registryPrefix }}/{{ .Values.hermesImage.repository }}:{{ .Values.hermesImage.tag }}"
- name: API_EXTERNAL_URL
  value: "{{ .Values.apiExternalUrl }}"
- name: AGENT_LITELLM_BASE_URL
  value: "{{ .Values.agentLitellmBaseUrl }}"
- name: COMMUNICATIONS_BASE_URL
  value: "http://{{ .Release.Name }}-communications:{{ .Values.communications.service.port }}/communications/v1"
- name: CREDENTIAL_GATEWAY_BASE_URL
  value: "http://{{ .Release.Name }}-gateway:{{ .Values.gateway.service.port }}/gateway/v1"
- name: EGRESS_PROXY_URL
  value: "http://{{ .Release.Name }}-egress:{{ .Values.egress.service.port }}"
- name: ORGANIZATION_LLM_BUDGET_ALERT_THRESHOLDS
  value: {{ .Values.organizationLlmBudgets.alertThresholds | quote }}
- name: AGENT_MODEL_ALLOWLIST
  value: "{{ .Values.agentModelAllowlist }}"
- name: ORGANIZATION_DEFAULT_AGENT_LIMIT
  value: {{ .Values.organizationDefaultAgentLimit | quote }}
- name: TIERS_MOCK_PAYMENTS
  value: {{ .Values.tiersMockPayments | default false | quote }}
- name: AGENT_FIRECRAWL_BASE_URL
  value: "{{ .Values.agentFirecrawlBaseUrl }}"
- name: PROMETHEUS_URL
  value: {{ .Values.prometheus.url | quote }}
- name: PROMETHEUS_USERNAME
  value: {{ .Values.prometheus.username | quote }}
- name: KUBELET_STATS_ENABLED
  value: {{ .Values.kubeletStats.enabled | quote }}
{{ include "agentbarn-api.restorePointEnv" . }}
{{- if .Values.managedUpdate.readyTimeoutSeconds }}
- name: AGENT_UPDATE_READY_TIMEOUT_SECONDS
  value: "{{ .Values.managedUpdate.readyTimeoutSeconds }}"
{{- end }}
{{- end }}

{{/*
The periodic jobs and the chart switch that turns each one on. Every job runs on the job
engine, in the jobs worker (jobs-worker-deployment.yaml); a job whose switch is off runs
nowhere. The names are the registry's in api/jobs_app.py, which also holds each job's
schedule, time limit and retries; api/tests/unit/test_jobs_app.py fails when the two
lists differ.
*/}}
{{- define "agentbarn-api.jobSwitches" -}}
activity-review: {{ if .Values.activityReview.enabled }}true{{ else }}false{{ end }}
agent-autostop: {{ if .Values.agentIdleAutostop.enabled }}true{{ else }}false{{ end }}
agent-health-check: true
agent-leftover-report: {{ if .Values.agentLeftoverReport.enabled }}true{{ else }}false{{ end }}
analytics-message-counts: {{ if eq (toString .Values.analyticsEnabled) "true" }}true{{ else }}false{{ end }}
anomaly-checks: {{ if .Values.anomalyChecks.enabled }}true{{ else }}false{{ end }}
artifact-purge: {{ if .Values.artifacts.purgeEnabled }}true{{ else }}false{{ end }}
cost-sync: {{ if .Values.costs.sync.enabled }}true{{ else }}false{{ end }}
event-delivery-reconciliation: {{ if .Values.eventDelivery.reconciliation.enabled }}true{{ else }}false{{ end }}
llm-budget-alerts: {{ if .Values.organizationLlmBudgets.alerts.enabled }}true{{ else }}false{{ end }}
llm-budget-reconciliation: {{ if .Values.organizationLlmBudgets.reconciliation.enabled }}true{{ else }}false{{ end }}
memory-purge: {{ if .Values.memory.enabled }}true{{ else }}false{{ end }}
oauth-purge: true
restore-point-reconciliation: {{ if .Values.restorePoints.reconciliation.enabled }}true{{ else }}false{{ end }}
restore-point-schedule: {{ if .Values.restorePoints.schedule.enabled }}true{{ else }}false{{ end }}
storage-move-resume: {{ if .Values.storageMoveResume.enabled }}true{{ else }}false{{ end }}
tier-sweep: {{ if .Values.tierSweep.enabled }}true{{ else }}false{{ end }}
volume-alerts: {{ if .Values.volumeAlerts.enabled }}true{{ else }}false{{ end }}
workflow-maintenance: true
{{- end }}

{{/* The jobs the worker runs, comma-separated: those whose switch is on. */}}
{{- define "agentbarn-api.enabledJobs" -}}
{{- $switches := include "agentbarn-api.jobSwitches" . | fromYaml -}}
{{- $enabled := list -}}
{{- range $name := keys $switches | sortAlpha -}}
{{- if get $switches $name -}}
{{- $enabled = append $enabled $name -}}
{{- end -}}
{{- end -}}
{{- join "," $enabled -}}
{{- end }}
