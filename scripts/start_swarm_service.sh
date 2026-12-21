#!/bin/bash

ROOT_DIR=$(dirname "$0")

usage()
{
    printf "Usage: $0 [-c <NEW_SERVICE_NAME> -r -f <DOCKER_SERVICE_NAME> -d]
    -r - Remove the service(s)
    -f - Specify the service(s)
    -l - Show the logs of the service(s)
    -d - Debug mode\n"
    exit 0
}

start_swarm_services()
{
    export HOSTNAME=$(hostname)

    if [ ! -z "$SERVICES" ];
    then
        for SERVICE in $SERVICES;
        do
            if [ ! -f $ROOT_DIR/$SERVICE/docker-compose-swarm.yaml ]; then
                echo "The service '$SERVICE' does not exist"
                exit 1
            fi

            DOCKER_FILES+=("$ROOT_DIR/$SERVICE/docker-compose-swarm.yaml")
        done
    else
        # Find all docker-compose-swarm.yaml files when no specific service is requested
        DOCKER_FILES=$(find $ROOT_DIR -maxdepth 2 -name "docker-compose-swarm.yaml" -type f)
    fi

    echo "Services: "
    [ ! -z "$DEBUG" ] && echo ${DOCKER_FILES[@]}

    for file in ${DOCKER_FILES[@]};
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

    start_swarm_services
}


main "$@"