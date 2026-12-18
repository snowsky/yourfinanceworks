# Encryption: how it works and how to operate it

This describes what the code does today. Anything not listed here (key
rotation, encrypted backups, external key vaults, monitoring dashboards) is
not implemented.

## What is encrypted

Sensitive columns use `EncryptedColumn` / `EncryptedJSON`
(`api/core/utils/column_encryptor.py`). Values are encrypted with
AES-256-GCM and stored as base64 (12-byte nonce + ciphertext + 16-byte tag).

Each organization has its own data key, stored in the master database table
`tenant_keys`, wrapped with the **master key**. A value is always encrypted
and decrypted with the key of the organization whose database it lives in,
including when an admin or a sync job opens another organization's database.

## The master key

Loaded at startup, in this order:

1. `MASTER_KEY` environment variable (base64 of exactly 32 bytes). If it is
   set but invalid, startup fails; there is no fallback.
2. The file at `MASTER_KEY_PATH` (default `/app/keys/master.key`).
3. Only if neither exists **and no organization keys exist yet**, a new
   master key is generated and written to `MASTER_KEY_PATH` (mode 0600).

If organization keys exist but the master key is missing or wrong, startup
fails instead of creating a new key, because a new key could not unwrap the
existing organization keys.

`KEY_VAULT_PROVIDER` must be `local` (the default). AWS KMS, Azure Key Vault
and HashiCorp Vault are refused at startup: storing organization keys in
them is not implemented.

## Backups

Back up these together; any one without the others cannot be read:

- every organization database (`tenant_N`),
- the master database (it holds `tenant_keys`),
- the master key (`MASTER_KEY` value or the `master.key` file).

Keep the master key out of the database backup location. Never let images
contain it: `api/.dockerignore` excludes `.env`, `keys/` and private keys.

## Keys are never replaced

An organization's key is created once. Creating it again (including two
processes racing at startup) keeps the stored key. Key rotation is refused
with an error: there is no re-encryption of existing data yet.

## Older unencrypted values

Values saved before a column was encrypted are read as they are and
encrypted the next time the record is saved. No bulk migration is needed.

## Troubleshooting

- **"DECRYPTION FAILED ... returning the stored value unchanged"** in the
  logs: the value could not be decrypted with that organization's key. The
  stored value is returned untouched (JSON columns return empty), so saving
  the record does not erase it. Check that the master key and the
  `tenant_keys` row match the backup the database came from.
- **Startup fails loading the master key**: `MASTER_KEY` is not valid base64
  of 32 bytes, or the file is missing while organization keys exist. Restore
  the original key; do not generate a new one.
- **Startup fails with "KEY_VAULT_PROVIDER ... is not supported"**: unset it
  or set it to `local`.
