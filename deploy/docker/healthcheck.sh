#!/bin/bash
# GET /ready without curl: succeeds only when PostgreSQL 19, pgvector and the
# nearest-neighbour probe answer as the engines expect.
set -eu
exec 3<>"/dev/tcp/127.0.0.1/${ANGA_PORT}"
printf 'GET /ready HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n' >&3
grep -q '"nearest":"near"' <&3
