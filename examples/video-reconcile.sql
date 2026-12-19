-- Optional, read-only PostgreSQL report. No URLs, prompts, private IDs, tokens or credentials.
-- Each returned row requires review. Never replay POST /v1/videos for reconciliation.
SELECT task_id, channel_id, submit_time, status, quota AS retained_quota,
       private_data::jsonb->'plugin_state'->>'httpsReserveSeconds' AS reserved_input_seconds,
       private_data::jsonb->'plugin_state'->>'outputSeconds' AS requested_output_seconds,
       private_data::jsonb->'plugin_state'->>'usageRechecks' AS read_retries,
       private_data::jsonb->'plugin_state'->>'usageReview' AS review_reason
FROM tasks
WHERE status = 'SUCCESS'
  AND private_data::jsonb->'plugin_state'->>'protocol' = 'meta'
  AND private_data::jsonb->'plugin_state'->>'usageReview' = 'incomplete'
ORDER BY id DESC;
