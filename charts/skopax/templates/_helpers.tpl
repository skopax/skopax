{{- define "skopax.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "skopax.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "skopax.selectorLabels" -}}
app.kubernetes.io/name: {{ include "skopax.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "skopax.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "skopax.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "skopax.image" -}}
{{- $tag := default .Chart.AppVersion .Values.image.tag -}}
{{- if .Values.image.digest -}}
{{- printf "%s:%s@%s" .Values.image.repository $tag .Values.image.digest -}}
{{- else -}}
{{- printf "%s:%s" .Values.image.repository $tag -}}
{{- end -}}
{{- end -}}

{{- define "skopax.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "skopax.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{- define "skopax.rbacName" -}}
{{- printf "%s-%s-reader" (include "skopax.fullname" .) .Release.Namespace | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "skopax.inlineSecret" -}}
{{- if and (not .Values.secrets.existingSecret) .Values.secrets.secretKey .Values.secrets.mongoUri -}}
true
{{- end -}}
{{- end -}}

{{- define "skopax.secretName" -}}
{{- if .Values.secrets.existingSecret -}}
{{- .Values.secrets.existingSecret -}}
{{- else -}}
{{- include "skopax.fullname" . -}}
{{- end -}}
{{- end -}}

{{- define "skopax.validate" -}}
{{- $baseUrl := required "baseUrl is required: set it to the public URL of this Skopax, for example https://skopax.example.com (it becomes SKOPAX_BASE_URL)" .Values.baseUrl -}}
{{- if and .Values.secrets.existingSecret (or .Values.secrets.secretKey .Values.secrets.mongoUri) -}}
{{- fail "set either secrets.existingSecret or the two values secrets.secretKey and secrets.mongoUri, not both" -}}
{{- end -}}
{{- if and (not .Values.secrets.existingSecret) (or (not .Values.secrets.secretKey) (not .Values.secrets.mongoUri)) -}}
{{- fail "SKOPAX_SECRET_KEY and MONGO_URI are required: point secrets.existingSecret at a Secret that holds them (keys secrets.secretKeyKey and secrets.mongoUriKey), or set both secrets.secretKey and secrets.mongoUri. The chart never generates a key, because a new key on upgrade would lock the install out of its sealed integration secrets" -}}
{{- end -}}
{{- if eq .Values.secrets.secretKeyKey .Values.secrets.mongoUriKey -}}
{{- fail "secrets.secretKeyKey and secrets.mongoUriKey must be different keys" -}}
{{- end -}}
{{- $reserved := list "SKOPAX_SECRET_KEY" "MONGO_URI" "SKOPAX_BASE_URL" "FORWARDED_ALLOW_IPS" -}}
{{- range $name, $value := .Values.env -}}
{{- if has $name $reserved -}}
{{- fail (printf "env.%s is set by the chart from baseUrl, secrets or forwardedAllowIps; remove it from env" $name) -}}
{{- end -}}
{{- end -}}
{{- range .Values.extraEnv -}}
{{- if has .name $reserved -}}
{{- fail (printf "extraEnv %s is set by the chart from baseUrl, secrets or forwardedAllowIps; remove it from extraEnv" .name) -}}
{{- end -}}
{{- end -}}
{{- if and .Values.ingress.enabled (not .Values.ingress.hosts) -}}
{{- fail "ingress.hosts is required when ingress.enabled is true" -}}
{{- end -}}
{{- if and .Values.ingress.enabled (not .Values.forwardedAllowIps) -}}
{{- fail "forwardedAllowIps is required when ingress.enabled is true: set it to the address range of your ingress controller pods, for example 10.0.0.0/8 (FORWARDED_ALLOW_IPS). Without it every client looks like the ingress and 20 wrong passwords from anyone pause password login for everyone" -}}
{{- end -}}
{{- if and .Values.networkPolicy.enabled (not .Values.networkPolicy.ingressFrom) -}}
{{- fail "networkPolicy.ingressFrom is required when networkPolicy.enabled is true: list the pods or namespaces that may reach Skopax, such as the ingress controller" -}}
{{- end -}}
{{- if and .Values.rbac.create (not .Values.serviceAccount.create) (not .Values.serviceAccount.name) -}}
{{- fail "rbac.create needs its own ServiceAccount: set serviceAccount.create to true, or name one in serviceAccount.name" -}}
{{- end -}}
{{- end -}}
