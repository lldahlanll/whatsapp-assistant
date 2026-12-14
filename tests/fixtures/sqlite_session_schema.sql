-- Skema session.db (SQLite) pada revisi i1a2b3c4d5e6, revisi terakhir sebelum pindah ke PostgreSQL.
-- Dibuat dari migrasi lama; dipakai test pemindah data. Jangan diubah.
CREATE TABLE alembic_version (
	version_num VARCHAR(32) NOT NULL, 
	CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);
CREATE TABLE finance_accounts (
	id VARCHAR(36) NOT NULL, 
	owner_jid VARCHAR(100) NOT NULL, 
	name VARCHAR(100) NOT NULL, 
	account_type VARCHAR(30) DEFAULT 'cash' NOT NULL, 
	currency VARCHAR(10) DEFAULT 'IDR' NOT NULL, 
	balance NUMERIC(18, 2) DEFAULT '0' NOT NULL, 
	is_active BOOLEAN DEFAULT '1' NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE finance_audit_log (
	id VARCHAR(36) NOT NULL, 
	owner_jid VARCHAR(100) NOT NULL, 
	entity_type VARCHAR(20) NOT NULL, 
	entity_id VARCHAR(36), 
	action VARCHAR(20) NOT NULL, 
	summary TEXT NOT NULL, 
	snapshot TEXT NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE "finance_budgets" (
	id VARCHAR(36) NOT NULL, 
	owner_jid VARCHAR(100) NOT NULL, 
	category_id VARCHAR(36) NOT NULL, 
	amount NUMERIC(18, 2) NOT NULL, 
	month INTEGER NOT NULL, 
	year INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	is_recurring BOOLEAN DEFAULT 1 NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_finance_budgets_owner_cat_month_year UNIQUE (owner_jid, category_id, month, year)
);
CREATE TABLE finance_categories (
	id VARCHAR(36) NOT NULL, 
	owner_jid VARCHAR(100) NOT NULL, 
	name VARCHAR(100) NOT NULL, 
	category_type VARCHAR(20) NOT NULL, 
	icon VARCHAR(10), 
	is_default BOOLEAN DEFAULT '0' NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE finance_transactions (
	id VARCHAR(36) NOT NULL, 
	owner_jid VARCHAR(100) NOT NULL, 
	account_id VARCHAR(36) NOT NULL, 
	transaction_type VARCHAR(20) NOT NULL, 
	amount NUMERIC(18, 2) NOT NULL, 
	category_id VARCHAR(36), 
	description TEXT, 
	transaction_date DATETIME NOT NULL, 
	transfer_to_account_id VARCHAR(36), 
	created_at DATETIME NOT NULL, human_tx_id VARCHAR(30), idempotency_key VARCHAR(100), is_reversed BOOLEAN DEFAULT '0' NOT NULL, reversal_of_id VARCHAR(36), deleted_at DATETIME, 
	PRIMARY KEY (id)
);
CREATE TABLE scheduled_tasks (
	id VARCHAR(36) NOT NULL, 
	owner_jid VARCHAR(100) NOT NULL, 
	chat_jid VARCHAR(100) NOT NULL, 
	short_id INTEGER NOT NULL, 
	kind VARCHAR(20) NOT NULL, 
	message TEXT NOT NULL, 
	recurrence VARCHAR(20) NOT NULL, 
	next_run_at DATETIME NOT NULL, 
	anchor_day INTEGER, 
	is_active BOOLEAN NOT NULL, 
	last_run_at DATETIME, 
	run_count INTEGER NOT NULL, 
	fail_count INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_scheduled_tasks_owner_short_id UNIQUE (owner_jid, short_id)
);
CREATE TABLE whatsapp_contacts (
	jid VARCHAR(100) NOT NULL, 
	name VARCHAR(100), 
	push_name VARCHAR(100), 
	is_business BOOLEAN NOT NULL, 
	PRIMARY KEY (jid)
);
CREATE TABLE whatsapp_conversations (
	jid VARCHAR(100) NOT NULL, 
	display_name VARCHAR(200), 
	last_message_at DATETIME, 
	unread_count INTEGER NOT NULL, 
	is_group BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (jid)
);
CREATE TABLE whatsapp_messages (
	id VARCHAR(100) NOT NULL, 
	chat_jid VARCHAR(100) NOT NULL, 
	sender_jid VARCHAR(100) NOT NULL, 
	text_content TEXT, 
	media_type VARCHAR(30) NOT NULL, 
	direction VARCHAR(20) NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	timestamp DATETIME NOT NULL, 
	push_name VARCHAR(100), 
	is_from_me BOOLEAN NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE whatsapp_sessions (
	id VARCHAR(100) NOT NULL, 
	phone_number VARCHAR(50), 
	status VARCHAR(50) NOT NULL, 
	created_at DATETIME NOT NULL, 
	last_connected_at DATETIME, 
	reconnect_attempts INTEGER NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_finance_accounts_owner_jid ON finance_accounts (owner_jid);
CREATE INDEX ix_finance_audit_log_owner_created ON finance_audit_log (owner_jid, created_at);
CREATE INDEX ix_finance_budgets_category_id ON finance_budgets (category_id);
CREATE INDEX ix_finance_budgets_owner_jid ON finance_budgets (owner_jid);
CREATE INDEX ix_finance_budgets_period ON finance_budgets (year, month);
CREATE INDEX ix_finance_categories_owner_jid ON finance_categories (owner_jid);
CREATE INDEX ix_finance_transactions_account_id ON finance_transactions (account_id);
CREATE INDEX ix_finance_transactions_date ON finance_transactions (transaction_date);
CREATE INDEX ix_finance_transactions_human_tx_id ON finance_transactions (human_tx_id);
CREATE INDEX ix_finance_transactions_idempotency_key ON finance_transactions (idempotency_key);
CREATE INDEX ix_finance_transactions_owner_jid ON finance_transactions (owner_jid);
CREATE INDEX ix_scheduled_tasks_due ON scheduled_tasks (is_active, next_run_at);
CREATE INDEX ix_scheduled_tasks_owner ON scheduled_tasks (owner_jid, is_active);
CREATE INDEX ix_whatsapp_conversations_last_message_at ON whatsapp_conversations (last_message_at);
CREATE INDEX ix_whatsapp_messages_chat_jid ON whatsapp_messages (chat_jid);
CREATE INDEX ix_whatsapp_messages_timestamp ON whatsapp_messages (timestamp);
CREATE UNIQUE INDEX uq_finance_categories_owner_type_name ON finance_categories (owner_jid, category_type, name);
CREATE UNIQUE INDEX uq_finance_transactions_owner_idem ON finance_transactions (owner_jid, idempotency_key) WHERE idempotency_key IS NOT NULL;
INSERT INTO alembic_version VALUES ('i1a2b3c4d5e6');
