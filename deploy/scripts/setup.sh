#!/usr/bin/env bash
# One-time (and safe to re-run): create or update everything on GCP with Terraform.
#   deploy/scripts/setup.sh
# Needs: gcloud logged in (gcloud auth login --update-adc) as a project owner, terraform, and
# deploy/terraform/terraform.tfvars (copy terraform.tfvars.example). Then: deploy/scripts/set_secret.sh for the
# API keys and the OAuth client (deploy/README.md, "First deploy").
source "$(dirname "$0")/common.sh"
TF="$REPO_ROOT/deploy/terraform"
BUCKET="${PROJECT}-liveminutes-tfstate"
[ -f "$TF/terraform.tfvars" ] || { echo "Missing $TF/terraform.tfvars: copy terraform.tfvars.example and fill it in."; exit 1; }

# Terraform's state: a private, versioned bucket (Cloud Storage free tier). Made once, outside Terraform.
if ! gcloud storage buckets describe "gs://$BUCKET" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud services enable storage.googleapis.com --project "$PROJECT"
  gcloud storage buckets create "gs://$BUCKET" --project "$PROJECT" --location us-central1 \
    --uniform-bucket-level-access --public-access-prevention
  gcloud storage buckets update "gs://$BUCKET" --versioning
fi

cd "$TF"
terraform init -input=false -reconfigure -backend-config="bucket=$BUCKET" >/dev/null
terraform apply -input=false -var "project_id=$PROJECT"
echo
echo "Site:                  $(terraform output -raw url)"
echo "OAuth redirect URI:    $(terraform output -raw oauth_redirect_uri)"
echo "GitHub repo variables: GCP_PROJECT=$PROJECT"
echo "                       GCP_WORKLOAD_IDENTITY_PROVIDER=$(terraform output -raw github_workload_identity_provider)"
echo "                       GCP_SERVICE_ACCOUNT=$(terraform output -raw github_service_account)"
