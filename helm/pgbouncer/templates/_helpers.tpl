{{- define "pgbouncer.selectorLabels" -}}
app.kubernetes.io/name: pgbouncer
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "pgbouncer.labels" -}}
{{ include "pgbouncer.selectorLabels" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{/* One "name pool_size reserve_pool_size" line per database, as files/start.sh reads them. */}}
{{- define "pgbouncer.databases" -}}
{{- range .Values.databases }}
{{ required "databases[].name is required" .name }} {{ required "databases[].poolSize is required" .poolSize | int }} {{ .reservePoolSize | default 0 | int }}
{{- end }}
{{- end }}
