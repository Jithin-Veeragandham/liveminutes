# Shared by the deploy scripts (sourced). Reads the project from gcloud's config or $GCP_PROJECT.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROJECT="${GCP_PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
ZONE="${GCP_ZONE:-us-central1-a}"
VM="${GCP_VM:-liveminutes}"
[ -n "$PROJECT" ] || { echo "No GCP project: gcloud config set project <id>, or GCP_PROJECT=<id>"; exit 1; }

# Run a command on the VM as root, over SSH through IAP (port 22 is closed to the internet).
on_vm() {
  gcloud compute ssh "$VM" --project "$PROJECT" --zone "$ZONE" --tunnel-through-iap --quiet \
    --command "sudo bash -c $(printf '%q' "$1")"
}

# Copy a local file to the VM (into the login user's home).
to_vm() {
  gcloud compute scp "$1" "$VM:$2" --project "$PROJECT" --zone "$ZONE" --tunnel-through-iap --quiet
}

site_url() {
  echo "https://$(gcloud compute instances describe "$VM" --project "$PROJECT" --zone "$ZONE" \
        --format='value(metadata.items[lm-host])')"
}
