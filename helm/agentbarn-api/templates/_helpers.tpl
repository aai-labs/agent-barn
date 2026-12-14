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
{{- end }}

{{/*
The API's own environment: what serving requests needs, and what starting an Agent needs, since
that builds the Agent's workload from these settings. The API deployment and the storage move
resume CronJob, which starts Agents again, both take it.
*/}}
{{- define "agentbarn-api.apiEnvFrom" -}}
- secretRef:
    name: {{ .Values.secretName }}
{{- if .Values.artifacts.existingSecret }}
- secretRef:
    name: {{ .Values.artifacts.existingSecret }}
{{- end }}
{{- if .Values.artifacts.existingSecret }}
- secretRef:
    name: {{ .Values.artifacts.provisionerSecret | required "artifacts.provisionerSecret is required for API provisioning" }}
{{- end }}
- secretRef:
    name: {{ .Values.litellmApiKeySecretName }}
{{- end }}

{{- define "agentbarn-api.apiEnv" -}}
{{- if .Values.memory.enabled }}
- name: MEMORY_RUNTIME_SERVICE_KEY
  valueFrom:
    secretKeyRef:
      name: {{ .Values.memory.hindsightSecretName }}
      key: AGENTBARN_MEMORY_SETTINGS_KEY
{{- end }}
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
- name: LITELLM_BASE_URL
  value: "{{ .Values.litellmBaseUrl }}"
- name: AGENT_LITELLM_BASE_URL
  value: "{{ .Values.agentLitellmBaseUrl }}"
- name: COMMUNICATIONS_BASE_URL
  value: "http://{{ .Release.Name }}-communications:{{ .Values.communications.service.port }}/communications/v1"
- name: CREDENTIAL_GATEWAY_BASE_URL
  value: "http://{{ .Release.Name }}-gateway:{{ .Values.gateway.service.port }}/gateway/v1"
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
