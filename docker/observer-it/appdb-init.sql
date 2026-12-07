-- Read-only role for the observer: can see pg_stat_activity (pg_monitor) but owns/writes nothing.
CREATE ROLE observer LOGIN PASSWORD 'obspw';
GRANT pg_monitor TO observer;
CREATE ROLE shop LOGIN PASSWORD 'shoppw';
