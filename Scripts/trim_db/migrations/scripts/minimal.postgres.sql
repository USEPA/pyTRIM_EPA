BEGIN;

DO $$
DECLARE
    target_scenario_id integer;
BEGIN
    -- MIRC
    -- Delete all simulations, including those for scenario 1.
    DELETE FROM mirc_simulation_consumption_breakdown;
    DELETE FROM mirc_simulation_parameter;
    DELETE FROM mirc_simulation_percentile;
    DELETE FROM mirc_simulation;

    -- Delete parameters and permissions of non-built-in profiles.
    DELETE FROM mirc_parameter_toxicity
    WHERE parameter_id IN (
        SELECT p.id
        FROM mirc_parameter AS p
        JOIN mirc_scenario AS s ON s.id = p.scenario_id
        WHERE s.is_builtin = false
    );

    DELETE FROM mirc_parameter
    WHERE scenario_id IN (
        SELECT id FROM mirc_scenario WHERE is_builtin = false
    );

    DELETE FROM mirc_scenario_permissions
    WHERE mirc_scenario_id IN (
        SELECT id FROM mirc_scenario WHERE is_builtin = false
    );

    DELETE FROM mirc_scenario
    WHERE is_builtin = false;

    -- TRIM
    FOR target_scenario_id IN
        SELECT id
        FROM scenario
        WHERE id != 1
        ORDER BY id
        FOR UPDATE
    LOOP
        DELETE FROM custom_parameter
        WHERE scenario_id = target_scenario_id;

        DELETE FROM scenario_chemicals
        WHERE scenario_id = target_scenario_id;

        DELETE FROM compartment_link
        WHERE sender_id IN (
            SELECT c.id
            FROM compartment AS c
            JOIN volume_element AS v ON v.id = c.volume_element_id
            JOIN parcel AS p ON p.id = v.parcel_id
            WHERE p.scenario_id = target_scenario_id
        )
        OR receiver_id IN (
            SELECT c.id
            FROM compartment AS c
            JOIN volume_element AS v ON v.id = c.volume_element_id
            JOIN parcel AS p ON p.id = v.parcel_id
            WHERE p.scenario_id = target_scenario_id
        );

        DELETE FROM compartment
        WHERE volume_element_id IN (
            SELECT v.id
            FROM volume_element AS v
            JOIN parcel AS p ON p.id = v.parcel_id
            WHERE p.scenario_id = target_scenario_id
        );

        DELETE FROM volume_element
        WHERE parcel_id IN (
            SELECT id FROM parcel WHERE scenario_id = target_scenario_id
        );

        DELETE FROM parcel
        WHERE scenario_id = target_scenario_id;

        DELETE FROM scenario_load_run_proc
        WHERE scenario_id = target_scenario_id;

        DELETE FROM scenario_permissions
        WHERE scenario_id = target_scenario_id;

        DELETE FROM scenario
        WHERE id = target_scenario_id;

        RAISE NOTICE 'Deleted scenario % and its selected contents',
            target_scenario_id;
    END LOOP;
END
$$;

-- USERS
DELETE FROM scenario_permissions WHERE user_id != 1;
DELETE FROM mirc_scenario_permissions WHERE user_id != 1;
DELETE FROM api_key WHERE user_id != 1;
DELETE FROM roles_users WHERE user_id != 1;
DELETE FROM public."user" WHERE id != 1;

COMMIT;

