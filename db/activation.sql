-- The reader and the activation command share this query. Scalar version
-- changes capture approvals, including grants. Rules cannot be edited in place.
SELECT encode(sha256(convert_to(jsonb_build_array(
    instance_id, boot_id, frozen, version,
    coalesce((SELECT jsonb_agg(jsonb_build_array(id,mode,enabled,version,rule_id)
                                  ORDER BY id COLLATE "C")
               FROM scope),'[]'::jsonb)
)::text,'UTF8')),'hex') FROM system_gate;
