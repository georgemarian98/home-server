#!/bin/bash

ROOT_DIR="$(dirname $(readlink -f "$0"))"

usage()
{
    printf "Usage: $0 [-c <NEW_SERVICE_NAME> -r -f <DOCKER_SERVICE_NAME> -d]
    -c - Create a new folder with the README and the docker compose file for the new service
    -r - Remove the service(s)
    -f - Specify the service(s)
    -l - Show the logs of the service(s)
    -d - Debug mode\n"
    exit 0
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

start_services()
{
    local DOCKER_FILES=()
    if [ ! -z "$SERVICES" ];
    then
        for SERVICE in $SERVICES;
        do
            if [ ! -f $ROOT_DIR/$SERVICE/docker-compose.yaml ]; then
                echo "The service '$SERVICE' does not exist"
                exit 1
            fi

            DOCKER_FILES+=("$ROOT_DIR/$SERVICE/docker-compose.yaml")
        done
    else
        # Find all docker-compose.yaml files when no specific service is requested
        DOCKER_FILES=$(find $ROOT_DIR -maxdepth 2 -name "docker-compose.yaml" -type f)
    fi

    echo "Services: "
    [ ! -z "$DEBUG" ] && echo ${DOCKER_FILES[@]}

    for file in ${DOCKER_FILES[@]};
    do
        local SERVICE_DIRECTORY=$(dirname $file)

        #  Use .env.compose file for processing the docker compose file
        if [[ -f $SERVICE_DIRECTORY/.env.compose ]]; then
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

main()
{
    COMMAND="RUN"
    SERVICES=""
    DEBUG=""

    while getopts "c:f:rdl" arg;
    do
        case $arg in
            c) create_new_service $OPTARG ;;
            f) SERVICES="$SERVICES $OPTARG" ;;
            r) COMMAND="REMOVE" ;;
            d) DEBUG="true" ;;
            l) COMMAND="LOGS" ;;
            *) usage
        esac
    done

    DOCKER_COMPOSE_CMD="docker-compose"
    if ! command -v $DOCKER_COMPOSE_CMD >/dev/null 2>&1
    then
        DOCKER_COMPOSE_CMD="docker compose"
    fi

    start_services
}


main "$@"
