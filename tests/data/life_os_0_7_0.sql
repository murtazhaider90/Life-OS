BEGIN TRANSACTION;
CREATE TABLE activity_events (
	id INTEGER NOT NULL, 
	device_id VARCHAR(80), 
	kind VARCHAR(40) NOT NULL, 
	occurred_at DATETIME NOT NULL, 
	duration_seconds INTEGER NOT NULL, 
	application VARCHAR(160), 
	domain VARCHAR(255), 
	idle_seconds INTEGER, 
	study_session_id INTEGER, 
	source VARCHAR(80) NOT NULL, 
	source_event_id VARCHAR(120), 
	provenance_type VARCHAR(17) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (source, source_event_id), 
	FOREIGN KEY(study_session_id) REFERENCES study_sessions (id) ON DELETE SET NULL
);
INSERT INTO "activity_events" VALUES(1,NULL,'app_sample','2027-06-01 10:00:00.000000',15,'matlab.exe',NULL,NULL,NULL,'desktop_agent',NULL,'OBSERVATION','2026-12-28 13:48:13.189144');
CREATE TABLE activity_labels (
	id INTEGER NOT NULL, 
	activity_event_id INTEGER NOT NULL, 
	label VARCHAR(32) NOT NULL, 
	rule_id INTEGER, 
	basis VARCHAR(255) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(activity_event_id) REFERENCES activity_events (id) ON DELETE CASCADE, 
	FOREIGN KEY(rule_id) REFERENCES activity_rules (id) ON DELETE SET NULL
);
CREATE TABLE activity_rules (
	id INTEGER NOT NULL, 
	target_type VARCHAR(32) NOT NULL, 
	pattern VARCHAR(255) NOT NULL, 
	label VARCHAR(32) NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE assessments (
	id INTEGER NOT NULL, 
	module VARCHAR(120) NOT NULL, 
	title VARCHAR(255) NOT NULL, 
	assessment_type VARCHAR(80) NOT NULL, 
	deadline DATETIME, 
	weight_percent FLOAT, 
	brief TEXT, 
	criteria_json TEXT NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	source_document_id INTEGER, 
	source_chunk_id INTEGER, 
	page INTEGER, 
	provenance_type VARCHAR(17) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_assessment_source_title UNIQUE (source_document_id, title), 
	FOREIGN KEY(source_document_id) REFERENCES course_documents (id) ON DELETE SET NULL, 
	FOREIGN KEY(source_chunk_id) REFERENCES course_chunks (id) ON DELETE SET NULL
);
INSERT INTO "assessments" VALUES(1,'Aerodynamics','Coursework report','coursework','2027-06-11 17:00:00.000000',40.0,'Coursework report deadline 2027-06-11 weight 40%','[]','extracted',1,1,NULL,'EXTERNAL_SOURCE','2026-12-28 13:48:13.171478');
CREATE TABLE calendar_events (
	id INTEGER NOT NULL, 
	title VARCHAR(240) NOT NULL, 
	starts_at DATETIME NOT NULL, 
	ends_at DATETIME NOT NULL, 
	event_type VARCHAR(80) NOT NULL, 
	provenance_type VARCHAR(17) NOT NULL, 
	source VARCHAR(80) NOT NULL, 
	source_ref VARCHAR(255), 
	PRIMARY KEY (id)
);
INSERT INTO "calendar_events" VALUES(1,'Dashboard lecture','2027-06-07 09:00:00.000000','2027-06-07 11:00:00.000000','fixed','FACT','manual_input',NULL);
INSERT INTO "calendar_events" VALUES(2,'Assistant lecture','2027-06-08 10:00:00.000000','2027-06-08 12:00:00.000000','fixed','FACT','voice_or_text_assistant',NULL);
CREATE TABLE course_chunks (
	id INTEGER NOT NULL, 
	document_id INTEGER NOT NULL, 
	chunk_index INTEGER NOT NULL, 
	page INTEGER, 
	content TEXT NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (document_id, chunk_index), 
	FOREIGN KEY(document_id) REFERENCES course_documents (id) ON DELETE CASCADE
);
INSERT INTO "course_chunks" VALUES(1,1,0,NULL,'Coursework report deadline 2027-06-11 weight 40%
Learning outcomes
Students should be able to explain boundary layer separation.');
CREATE TABLE course_documents (
	id INTEGER NOT NULL, 
	title VARCHAR(255) NOT NULL, 
	module VARCHAR(120), 
	week VARCHAR(40), 
	topic VARCHAR(160), 
	document_type VARCHAR(80) NOT NULL, 
	provenance_type VARCHAR(17) NOT NULL, 
	source VARCHAR(80) NOT NULL, 
	academic_year VARCHAR(30), 
	original_filename VARCHAR(255) NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	ingested_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "course_documents" VALUES(1,'handbook.txt','Aerodynamics',NULL,NULL,'handbook','EXTERNAL_SOURCE','user_upload',NULL,'handbook.txt','f78065d345aae80cc2dc480fb192ca6436cbc7ad8aac7692c867beca5f577851','2026-12-28 13:48:13.159612');
CREATE TABLE evidence_records (
	id INTEGER NOT NULL, 
	provenance_type VARCHAR(17) NOT NULL, 
	source VARCHAR(80) NOT NULL, 
	source_ref VARCHAR(255), 
	value_json TEXT NOT NULL, 
	confidence FLOAT, 
	observed_at DATETIME NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE focus_domain_rules (
	id INTEGER NOT NULL, 
	domain VARCHAR(255) NOT NULL, 
	reason VARCHAR(255), 
	enabled BOOLEAN NOT NULL, 
	adguard_rule_owned BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE inferences (
	id INTEGER NOT NULL, 
	inference_key VARCHAR(120) NOT NULL, 
	domain VARCHAR(80) NOT NULL, 
	conclusion TEXT NOT NULL, 
	confidence FLOAT NOT NULL, 
	evidence_count INTEGER NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	evidence_json TEXT NOT NULL, 
	contradictory_evidence_json TEXT NOT NULL, 
	date_range_start DATETIME, 
	date_range_end DATETIME, 
	generated_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE intervention_events (
	id INTEGER NOT NULL, 
	kind VARCHAR(80) NOT NULL, 
	target VARCHAR(255) NOT NULL, 
	status VARCHAR(40) NOT NULL, 
	requested_at DATETIME NOT NULL, 
	applied_at DATETIME, 
	expires_at DATETIME, 
	details_json TEXT NOT NULL, 
	source VARCHAR(80) NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE learning_objectives (
	id INTEGER NOT NULL, 
	module VARCHAR(120) NOT NULL, 
	topic VARCHAR(160), 
	subtopic VARCHAR(160), 
	objective TEXT NOT NULL, 
	assessment_relevance VARCHAR(32) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	source_document_id INTEGER NOT NULL, 
	source_chunk_id INTEGER NOT NULL, 
	page INTEGER, 
	provenance_type VARCHAR(17) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_learning_objective_source UNIQUE (source_chunk_id, objective), 
	FOREIGN KEY(source_document_id) REFERENCES course_documents (id) ON DELETE CASCADE, 
	FOREIGN KEY(source_chunk_id) REFERENCES course_chunks (id) ON DELETE CASCADE
);
INSERT INTO "learning_objectives" VALUES(1,'Aerodynamics',NULL,NULL,'explain boundary layer separation','unknown','extracted',1,1,NULL,'EXTERNAL_SOURCE','2026-12-28 13:48:13.172165');
CREATE TABLE meal_records (
	id INTEGER NOT NULL, 
	consumed_at DATETIME NOT NULL, 
	meal_type VARCHAR(40) NOT NULL, 
	size_rating INTEGER, 
	notes TEXT, 
	source VARCHAR(80) NOT NULL, 
	source_ref VARCHAR(255), 
	provenance_type VARCHAR(17) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE mistake_records (
	id INTEGER NOT NULL, 
	module VARCHAR(120) NOT NULL, 
	topic VARCHAR(160) NOT NULL, 
	learning_objective VARCHAR(255), 
	occurred_at DATETIME NOT NULL, 
	mistake_type VARCHAR(80), 
	description TEXT NOT NULL, 
	correction TEXT, 
	source_material VARCHAR(255), 
	study_attempt_id INTEGER, 
	resolved BOOLEAN NOT NULL, 
	provenance_type VARCHAR(17) NOT NULL, 
	source VARCHAR(80) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(study_attempt_id) REFERENCES study_attempts (id) ON DELETE SET NULL
);
CREATE TABLE plan_blocks (
	id INTEGER NOT NULL, 
	plan_date DATE NOT NULL, 
	task_id INTEGER NOT NULL, 
	starts_at DATETIME NOT NULL, 
	ends_at DATETIME NOT NULL, 
	rationale TEXT NOT NULL, 
	evidence_json TEXT NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE
);
CREATE TABLE sleep_records (
	id INTEGER NOT NULL, 
	sleep_start DATETIME NOT NULL, 
	sleep_end DATETIME NOT NULL, 
	quality INTEGER, 
	source VARCHAR(80) NOT NULL, 
	source_ref VARCHAR(255), 
	provenance_type VARCHAR(17) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
INSERT INTO "sleep_records" VALUES(1,'2027-06-01 01:00:00.000000','2027-06-01 07:00:00.000000',NULL,'voice_or_text_assistant',NULL,'USER_ESTIMATE','2026-12-28 13:48:13.199587');
CREATE TABLE study_attempts (
	id INTEGER NOT NULL, 
	study_session_id INTEGER, 
	module VARCHAR(120) NOT NULL, 
	topic VARCHAR(160) NOT NULL, 
	learning_objective VARCHAR(255), 
	attempted_at DATETIME NOT NULL, 
	correct_count INTEGER, 
	total_count INTEGER, 
	confidence INTEGER, 
	difficulty INTEGER, 
	source_material VARCHAR(255), 
	notes TEXT, 
	provenance_type VARCHAR(17) NOT NULL, 
	source VARCHAR(80) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(study_session_id) REFERENCES study_sessions (id) ON DELETE SET NULL
);
INSERT INTO "study_attempts" VALUES(1,NULL,'Aerodynamics','Separation',NULL,'2027-06-01 10:00:00.000000',2,6,4,NULL,NULL,NULL,'OBSERVATION','manual_input','2026-12-28 13:48:13.179696');
CREATE TABLE study_sessions (
	id INTEGER NOT NULL, 
	task_id INTEGER, 
	module VARCHAR(120), 
	topic VARCHAR(160), 
	planned_start DATETIME, 
	actual_start DATETIME, 
	ended_at DATETIME, 
	planned_minutes INTEGER NOT NULL, 
	focus_rating INTEGER, 
	energy_rating INTEGER, 
	difficulty_rating INTEGER, 
	confused BOOLEAN, 
	music_on BOOLEAN, 
	completed BOOLEAN NOT NULL, 
	notes TEXT, 
	provenance_type VARCHAR(17) NOT NULL, 
	source VARCHAR(80) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE SET NULL
);
CREATE TABLE tasks (
	id INTEGER NOT NULL, 
	title VARCHAR(240) NOT NULL, 
	module VARCHAR(120), 
	topic VARCHAR(160), 
	objective TEXT, 
	expected_output TEXT, 
	source_material TEXT, 
	duration_minutes INTEGER NOT NULL, 
	difficulty INTEGER NOT NULL, 
	priority INTEGER NOT NULL, 
	deadline DATETIME, 
	completed BOOLEAN NOT NULL, 
	provenance_type VARCHAR(17) NOT NULL, 
	source VARCHAR(80) NOT NULL, 
	created_at DATETIME NOT NULL, 
	completed_at DATETIME, 
	PRIMARY KEY (id)
);
INSERT INTO "tasks" VALUES(1,'Dashboard task','Aerodynamics',NULL,NULL,NULL,NULL,30,3,3,'2027-06-10 16:00:00.000000',0,'FACT','manual_input','2026-12-28 13:48:13.140027',NULL);
CREATE TABLE training_records (
	id INTEGER NOT NULL, 
	starts_at DATETIME NOT NULL, 
	duration_minutes INTEGER NOT NULL, 
	intensity INTEGER, 
	modality VARCHAR(120), 
	source VARCHAR(80) NOT NULL, 
	source_ref VARCHAR(255), 
	provenance_type VARCHAR(17) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE user_state_inputs (
	id INTEGER NOT NULL, 
	observed_at DATETIME NOT NULL, 
	energy INTEGER, 
	focus INTEGER, 
	difficulty INTEGER, 
	confused BOOLEAN, 
	study_session_id INTEGER, 
	provenance_type VARCHAR(17) NOT NULL, 
	source VARCHAR(80) NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(study_session_id) REFERENCES study_sessions (id) ON DELETE SET NULL
);
CREATE TABLE weekly_plan_blocks (
	id INTEGER NOT NULL, 
	weekly_plan_id INTEGER NOT NULL, 
	task_id INTEGER NOT NULL, 
	plan_date DATE NOT NULL, 
	starts_at DATETIME NOT NULL, 
	ends_at DATETIME NOT NULL, 
	sequence INTEGER NOT NULL, 
	minimum_viable BOOLEAN NOT NULL, 
	rationale TEXT NOT NULL, 
	evidence_json TEXT NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(weekly_plan_id) REFERENCES weekly_plans (id) ON DELETE CASCADE, 
	FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE
);
CREATE TABLE weekly_plans (
	id INTEGER NOT NULL, 
	week_start DATE NOT NULL, 
	version INTEGER NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	reason VARCHAR(80) NOT NULL, 
	window_start_hour INTEGER NOT NULL, 
	window_end_hour INTEGER NOT NULL, 
	max_block_minutes INTEGER NOT NULL, 
	required_minutes INTEGER NOT NULL, 
	scheduled_minutes INTEGER NOT NULL, 
	capacity_shortfall_minutes INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_evidence_records_source ON evidence_records (source);
CREATE INDEX ix_evidence_records_provenance_type ON evidence_records (provenance_type);
CREATE INDEX ix_evidence_records_observed_at ON evidence_records (observed_at);
CREATE INDEX ix_tasks_completed ON tasks (completed);
CREATE INDEX ix_tasks_deadline ON tasks (deadline);
CREATE INDEX ix_tasks_module ON tasks (module);
CREATE INDEX ix_tasks_topic ON tasks (topic);
CREATE INDEX ix_calendar_events_starts_at ON calendar_events (starts_at);
CREATE INDEX ix_calendar_events_ends_at ON calendar_events (ends_at);
CREATE INDEX ix_course_documents_module ON course_documents (module);
CREATE INDEX ix_course_documents_topic ON course_documents (topic);
CREATE UNIQUE INDEX ix_course_documents_sha256 ON course_documents (sha256);
CREATE INDEX ix_activity_rules_target_type ON activity_rules (target_type);
CREATE INDEX ix_activity_rules_label ON activity_rules (label);
CREATE INDEX ix_activity_rules_pattern ON activity_rules (pattern);
CREATE INDEX ix_activity_rules_enabled ON activity_rules (enabled);
CREATE INDEX ix_weekly_plans_week_start ON weekly_plans (week_start);
CREATE INDEX ix_weekly_plans_status ON weekly_plans (status);
CREATE INDEX ix_inferences_generated_at ON inferences (generated_at);
CREATE INDEX ix_inferences_domain ON inferences (domain);
CREATE INDEX ix_inferences_status ON inferences (status);
CREATE INDEX ix_inferences_inference_key ON inferences (inference_key);
CREATE INDEX ix_sleep_records_sleep_end ON sleep_records (sleep_end);
CREATE INDEX ix_sleep_records_sleep_start ON sleep_records (sleep_start);
CREATE INDEX ix_training_records_starts_at ON training_records (starts_at);
CREATE INDEX ix_meal_records_consumed_at ON meal_records (consumed_at);
CREATE UNIQUE INDEX ix_focus_domain_rules_domain ON focus_domain_rules (domain);
CREATE INDEX ix_focus_domain_rules_enabled ON focus_domain_rules (enabled);
CREATE INDEX ix_intervention_events_kind ON intervention_events (kind);
CREATE INDEX ix_intervention_events_expires_at ON intervention_events (expires_at);
CREATE INDEX ix_intervention_events_status ON intervention_events (status);
CREATE INDEX ix_intervention_events_requested_at ON intervention_events (requested_at);
CREATE INDEX ix_study_sessions_module ON study_sessions (module);
CREATE INDEX ix_study_sessions_topic ON study_sessions (topic);
CREATE INDEX ix_course_chunks_document_id ON course_chunks (document_id);
CREATE INDEX ix_plan_blocks_plan_date ON plan_blocks (plan_date);
CREATE INDEX ix_plan_blocks_starts_at ON plan_blocks (starts_at);
CREATE INDEX ix_weekly_plan_blocks_minimum_viable ON weekly_plan_blocks (minimum_viable);
CREATE INDEX ix_weekly_plan_blocks_task_id ON weekly_plan_blocks (task_id);
CREATE INDEX ix_weekly_plan_blocks_plan_date ON weekly_plan_blocks (plan_date);
CREATE INDEX ix_weekly_plan_blocks_starts_at ON weekly_plan_blocks (starts_at);
CREATE INDEX ix_weekly_plan_blocks_weekly_plan_id ON weekly_plan_blocks (weekly_plan_id);
CREATE INDEX ix_activity_events_kind ON activity_events (kind);
CREATE INDEX ix_activity_events_application ON activity_events (application);
CREATE INDEX ix_activity_events_source ON activity_events (source);
CREATE INDEX ix_activity_events_study_session_id ON activity_events (study_session_id);
CREATE INDEX ix_activity_events_occurred_at ON activity_events (occurred_at);
CREATE INDEX ix_activity_events_device_id ON activity_events (device_id);
CREATE INDEX ix_activity_events_domain ON activity_events (domain);
CREATE INDEX ix_user_state_inputs_study_session_id ON user_state_inputs (study_session_id);
CREATE INDEX ix_user_state_inputs_observed_at ON user_state_inputs (observed_at);
CREATE INDEX ix_study_attempts_learning_objective ON study_attempts (learning_objective);
CREATE INDEX ix_study_attempts_study_session_id ON study_attempts (study_session_id);
CREATE INDEX ix_study_attempts_topic ON study_attempts (topic);
CREATE INDEX ix_study_attempts_module ON study_attempts (module);
CREATE INDEX ix_study_attempts_attempted_at ON study_attempts (attempted_at);
CREATE INDEX ix_learning_objectives_source_chunk_id ON learning_objectives (source_chunk_id);
CREATE INDEX ix_learning_objectives_source_document_id ON learning_objectives (source_document_id);
CREATE INDEX ix_learning_objectives_subtopic ON learning_objectives (subtopic);
CREATE INDEX ix_learning_objectives_module ON learning_objectives (module);
CREATE INDEX ix_learning_objectives_status ON learning_objectives (status);
CREATE INDEX ix_learning_objectives_topic ON learning_objectives (topic);
CREATE INDEX ix_learning_objectives_assessment_relevance ON learning_objectives (assessment_relevance);
CREATE INDEX ix_assessments_source_chunk_id ON assessments (source_chunk_id);
CREATE INDEX ix_assessments_source_document_id ON assessments (source_document_id);
CREATE INDEX ix_assessments_module ON assessments (module);
CREATE INDEX ix_assessments_status ON assessments (status);
CREATE INDEX ix_assessments_title ON assessments (title);
CREATE INDEX ix_assessments_assessment_type ON assessments (assessment_type);
CREATE INDEX ix_assessments_deadline ON assessments (deadline);
CREATE UNIQUE INDEX ix_activity_labels_activity_event_id ON activity_labels (activity_event_id);
CREATE INDEX ix_activity_labels_label ON activity_labels (label);
CREATE INDEX ix_mistake_records_study_attempt_id ON mistake_records (study_attempt_id);
CREATE INDEX ix_mistake_records_resolved ON mistake_records (resolved);
CREATE INDEX ix_mistake_records_learning_objective ON mistake_records (learning_objective);
CREATE INDEX ix_mistake_records_module ON mistake_records (module);
CREATE INDEX ix_mistake_records_mistake_type ON mistake_records (mistake_type);
CREATE INDEX ix_mistake_records_topic ON mistake_records (topic);
CREATE INDEX ix_mistake_records_occurred_at ON mistake_records (occurred_at);
COMMIT;