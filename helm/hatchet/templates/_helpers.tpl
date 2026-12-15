{{- define "hatchet.selectorLabels" -}}
app.kubernetes.io/name: hatchet
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "hatchet.labels" -}}
{{ include "hatchet.selectorLabels" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}
