#!/bin/bash

ROOT_DIR=$(dirname "$0")

usage()
{
    printf "Usage: $0 -c <NEW_SERVICE_NAME> -r -f <DOCKER_SERVICE_NAME> -d
    -c - Create a new folder with the README and the docker compose file for the new service
    -r - Remove the service(s)
    -f - Start/Remove just a specific service(s)
    -s - Deploy the stack in swarm mode
    -l - Show the logs of the service(s)
    -d - Debug mode\n"
    exit 1
}

create_new_service()
{
    local SERVICE_NAME=$1
    if [[ -f $SERVICE_NAME ]]; then
        echo "The service '$SERVICE_NAME' already exists"
        exit 1
    fi
    
    mkdir ./$SERVICE_NAME
    printf "# ${SERVICE_NAME^}\n" > ./$SERVICE_NAME/README.md
    
    cat << EOF > ./$SERVICE_NAME/docker-compose.yaml
---

services:
  ${SERVICE_NAME}:
    image: __SERVICE_IMAGE__ # Change to the service image
    container_name: ${SERVICE_NAME}
    restart: unless-stopped    
    pull_policy: always
    networks:
      - frontend
    labels:
      - "traefik.http.routers.${SERVICE_NAME}.rule=Host(\`${SERVICE_NAME}.rlgland.site\`)"
      - "traefik.http.routers.${SERVICE_NAME}.entrypoints=websecure"
      - "traefik.http.routers.${SERVICE_NAME}.tls.certresolver=cloudflare"
      - "traefik.http.services.${SERVICE_NAME}.loadbalancer.server.port=__SERVICE_PORT__" # Change to the internal port of the service

networks:
  frontend:
    external: true
EOF

    exit 0
}

main()
{
    # Initialize the homelab networks if they don't exist
    docker network inspect frontend >/dev/null 2>&1 || docker network create frontend
    docker network inspect backend >/dev/null 2>&1 || docker network create backend
    
    # Find all docker-compose.yaml files and if a specific service is requested, filter the results
    local DOCKER_FILES=$(find $ROOT_DIR -maxdepth 2 -name "docker-compose.yaml" -type f)
    if [ ! -z "$SERVICES" ];
    then
        DOCKER_FILES=$(echo "$DOCKER_FILES" | grep -E "/($SERVICES)/docker-compose.yaml$")
    fi

    echo "Services: "
    [ ! -z "$DEBUG" ] && echo $DOCKER_FILES

    for file in $DOCKER_FILES;
    do
        local SERVICE_DIRECTORY=$(dirname $file)
        if [[ -f $SERVICE_DIRECTORY/.env.compose ]]; then
            # .env.compose file exists, use it for processing the docker compose file
            ADDITIONAL_ENV_FILE="--env-file $SERVICE_DIRECTORY/.env.compose"
        fi

        DOCKER_COMMAND="$DOCKER_COMPOSE_CMD -f $file --env-file $ROOT_DIR/.env $ADDITIONAL_ENV_FILE"

        case $COMMAND in
            "RUN") 
                # Start the service
                $DOCKER_COMMAND pull
                $DOCKER_COMMAND up -d
                ;;

            "REMOVE") 
                # Remove the service
                $DOCKER_COMMAND  down
                ;;

            "LOGS") 
                # Show the logs of the service
                $DOCKER_COMMAND logs
                ;;
        esac
        echo "---------------------------------------------------"
    done
}

main_swarm()
{
    # Find all docker-compose.yaml files and if a specific service is requested, filter the results
    docker network inspect frontend-swarm >/dev/null 2>&1 || docker network create frontend-swarm --driver=overlay --attachable
    docker network inspect backend-swarm >/dev/null 2>&1 || docker network create backend-swarm --driver=overlay
    export HOSTNAME=$(hostname)

    local DOCKER_FILES=$(find $ROOT_DIR -maxdepth 2 -name "docker-compose-swarm.yaml" -type f)
    if [ ! -z "$SERVICES" ];
    then
        DOCKER_FILES=$(echo "$DOCKER_FILES" | grep -E "/($SERVICES)/docker-compose-swarm.yaml$")
    fi

    echo "Services: "

    for file in $DOCKER_FILES;
    do
        local SERVICE_DIRECTORY=$(dirname $file)
        local SERVICE_NAME=$(basename $SERVICE_DIRECTORY)

        if [[ -f $SERVICE_DIRECTORY/.env.compose ]]; then
            # .env.compose file exists, use it for processing the docker compose file
            ADDITIONAL_ENV_FILE="--env-file $SERVICE_DIRECTORY/.env.compose"
        fi

        case $COMMAND in
            "RUN") 
                # Substitute environment variables from both .env and .env.compose and get the final compose file
                $DOCKER_COMPOSE_CMD -f $file --env-file $ROOT_DIR/.env $ADDITIONAL_ENV_FILE config | tail -n +2> docker-compose-merged.yaml
                
                # Start the service
                $DOCKER_COMPOSE_CMD -f docker-compose-merged.yaml --env-file $ROOT_DIR/.env $ADDITIONAL_ENV_FILE pull
                docker stack deploy -c docker-compose-merged.yaml $SERVICE_NAME
                ;;

            "REMOVE") 
                # Remove the swarm service
                docker stack rm $SERVICE_NAME
                ;;

            "LOGS") 
                # Show the logs of the service
                docker service logs $SERVICE_NAME
                ;;
        esac
        echo "---------------------------------------------------"
    done
}

COMMAND="RUN"
SERVICES=""
DEBUG=""
SWARM=""

while getopts "c:f:rdsl" arg;
do
    case $arg in
        c) create_new_service $OPTARG ;;
        f) SERVICES="$SERVICES|$OPTARG" ;;
        r) COMMAND="REMOVE" ;;
        d) DEBUG="true" ;;
        s) SWARM="true" ;;
        l) COMMAND="LOGS" ;;
        *) usage
    esac
done

DOCKER_COMPOSE_CMD="docker-compose"
if ! command -v $DOCKER_COMPOSE_CMD >/dev/null 2>&1
then
    DOCKER_COMPOSE_CMD="docker compose"
fi

# TODO: dry-run for debug mode
if [ ! -z "$SWARM" ];
then
    main_swarm
    exit 0
fi
main
