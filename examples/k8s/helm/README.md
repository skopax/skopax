# Skopax on Kubernetes with Helm

Example values files for the Helm chart in [charts/skopax](../../../charts/skopax/README.md). The chart is published with every release at `oci://ghcr.io/skopax/charts/skopax`.

| File | What it shows |
|---|---|
| `values.yaml` | The minimum: the public URL and a Secret you made. |
| `values-mongodb-in-cluster.yaml` | A MongoDB in the same cluster (an operator or a chart of your choice, in the namespace `mongodb`), with a NetworkPolicy that lets Skopax reach DNS, that MongoDB and HTTPS outside the cluster. |
| `values-ingress.yaml` | An Ingress with TLS and the address range of the ingress controller pods. |

Make the Secret first. The chart never generates the key, because a new key on a later upgrade would lock the install out of its sealed integration secrets:

    kubectl create namespace skopax
    kubectl --namespace skopax create secret generic skopax \
      --from-literal=secret-key="$(openssl rand -hex 32)" \
      --from-literal=mongo-uri='mongodb://mongodb.mongodb.svc.cluster.local:27017/skopax'

Keep the key somewhere safe: a sealed or external secret, or your password manager. Then install:

    helm install skopax oci://ghcr.io/skopax/charts/skopax --version X.Y.Z \
      --namespace skopax --values values.yaml

The Search by meaning service is not part of the chart; apply [examples/k8s/embed](../embed/README.md) and point Skopax at it with `extraEnv` (see the chart README).
