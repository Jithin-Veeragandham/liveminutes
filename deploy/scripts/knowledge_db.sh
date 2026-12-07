#!/usr/bin/env bash
# Create the knowledge base's database on the existing Cloud SQL instance. Once; safe to run again.
#   deploy/scripts/knowledge_db.sh            (gcloud logged in as a project owner, project set)
# Makes, on instance liveminutes-db:
#   database "knowledge" and user "knowledge" (pgvector: the bridge creates the extension and its tables on start)
#   secret liveminutes-knowledge-db-password (a generated password; reused if it exists), readable by the VM
# Done with gcloud, not Terraform (deploy/terraform/ doesn't know about it; `terraform import` can adopt it later).
# Takes effect on the next deploy: up.sh puts LIVEMINUTES_DB_URL in the VM's .env, and the bridge then keeps the
# knowledge base in Postgres instead of memory.
source "$(dirname "$0")/common.sh"
INSTANCE="${GCP_SQL_INSTANCE:-liveminutes-db}"
SECRET=liveminutes-knowledge-db-password
VM_SA="liveminutes-vm@$PROJECT.iam.gserviceaccount.com"
echo "project $PROJECT, Cloud SQL instance $INSTANCE"
gcloud sql instances describe "$INSTANCE" --project "$PROJECT" --format='value(name)' >/dev/null

# 1. the database
if gcloud sql databases describe knowledge --instance "$INSTANCE" --project "$PROJECT" >/dev/null 2>&1; then
  echo "database knowledge: already there"
else
  gcloud sql databases create knowledge --instance "$INSTANCE" --project "$PROJECT" --quiet
  echo "database knowledge: created"
fi

# 2. the password, kept in Secret Manager (generated once, never printed)
if ! gcloud secrets describe "$SECRET" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud secrets create "$SECRET" --project "$PROJECT" --replication-policy=automatic --quiet >/dev/null
fi
PASSWORD=$(gcloud secrets versions access latest --secret "$SECRET" --project "$PROJECT" 2>/dev/null || true)
if [ -z "$PASSWORD" ]; then
  PASSWORD=$(openssl rand -hex 24)
  printf '%s' "$PASSWORD" | gcloud secrets versions add "$SECRET" --project "$PROJECT" --data-file=- >/dev/null
  echo "secret $SECRET: new password stored"
else
  echo "secret $SECRET: reusing the stored password"
fi

# 3. the user, with that password
if gcloud sql users list --instance "$INSTANCE" --project "$PROJECT" --format='value(name)' | grep -qx knowledge; then
  gcloud sql users set-password knowledge --instance "$INSTANCE" --project "$PROJECT" --password "$PASSWORD" --quiet >/dev/null
  echo "user knowledge: password set"
else
  gcloud sql users create knowledge --instance "$INSTANCE" --project "$PROJECT" --password "$PASSWORD" --quiet >/dev/null
  echo "user knowledge: created"
fi

# 4. the VM may read the password (up.sh reads it on every deploy)
gcloud secrets add-iam-policy-binding "$SECRET" --project "$PROJECT" --member "serviceAccount:$VM_SA" \
  --role roles/secretmanager.secretAccessor --quiet >/dev/null
echo "secret $SECRET: readable by $VM_SA"
echo "Done. Deploy (deploy/scripts/deploy.sh) to switch the knowledge base from memory to this database."
