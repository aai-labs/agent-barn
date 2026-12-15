{{- define "hatchet.selectorLabels" -}}
app.kubernetes.io/name: hatchet
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "hatchet.labels" -}}
{{ include "hatchet.selectorLabels" . }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
{{- end }}

{{/*
The role's and the administrator's passwords, as `.Values.generated.database` and
`.Values.generated.admin` after this is included. Each is the value given, else the one
already in the release's Secret, else a new random one: an install needs no password from
the deploy, and an upgrade keeps what the first install made. They are kept on .Values so
every template of one render sees the same pair.
*/}}
{{- define "hatchet.passwords" -}}
{{- if not .Values.generated -}}
{{- $existing := (lookup "v1" "Secret" .Release.Namespace .Values.secretName | default dict).data | default dict -}}
{{- $database := .Values.database.password | default (get $existing "DATABASE_PASSWORD" | default "" | b64dec) | default (randAlphaNum 32) -}}
{{- /* The engine wants a capital, a small letter and a digit in at most 32 characters. */ -}}
{{- $admin := .Values.admin.password | default (get $existing "ADMIN_PASSWORD" | default "" | b64dec) | default (printf "Aa1%s" (randAlphaNum 24)) -}}
{{- $_ := set .Values "generated" (dict "database" $database "admin" $admin) -}}
{{- end -}}
{{- end }}
