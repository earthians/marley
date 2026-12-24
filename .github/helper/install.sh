#!/bin/bash

set -ex

cd ~ || exit

sudo apt update
sudo apt remove mysql-server mysql-client
DB=${DB:-mariadb}

sudo apt install libcups2-dev redis-server mariadb-client postgresql-client

pip install frappe-bench

branchtoclone=${GITHUB_BASE_REF:-${GITHUB_REF##*/}}

git clone https://github.com/frappe/frappe --branch "${branchtoclone}" --depth 1
bench init --skip-assets --frappe-path ~/frappe --python "$(which python)" frappe-bench

mkdir ~/frappe-bench/sites/test_site

if [ "$DB" == "postgres" ]; then
    cp "${GITHUB_WORKSPACE}/.github/helper/site_config_postgres.json" ~/frappe-bench/sites/test_site/site_config.json

    export PGPASSWORD=travis
    psql -h 127.0.0.1 -p 5432 -U postgres -c "CREATE DATABASE test_frappe"
    psql -h 127.0.0.1 -p 5432 -U postgres -c "CREATE USER test_frappe WITH PASSWORD 'test_frappe'"
else
    cp -r "${GITHUB_WORKSPACE}/.github/helper/site_config.json" ~/frappe-bench/sites/test_site/

    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "SET GLOBAL character_set_server = 'utf8mb4'"
    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "SET GLOBAL collation_server = 'utf8mb4_unicode_ci'"

    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "CREATE USER 'test_frappe'@'localhost' IDENTIFIED BY 'test_frappe'"
    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "CREATE DATABASE test_frappe"
    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "GRANT ALL PRIVILEGES ON \`test_frappe\`.* TO 'test_frappe'@'localhost'"

    mariadb --host 127.0.0.1 --port 3306 -u root -proot -e "FLUSH PRIVILEGES"
fi

install_whktml() {
    wget -O /tmp/wkhtmltox.tar.xz https://github.com/frappe/wkhtmltopdf/raw/master/wkhtmltox-0.12.3_linux-generic-amd64.tar.xz
    tar -xf /tmp/wkhtmltox.tar.xz -C /tmp
    sudo mv /tmp/wkhtmltox/bin/wkhtmltopdf /usr/local/bin/wkhtmltopdf
    sudo chmod o+x /usr/local/bin/wkhtmltopdf
}
install_whktml &

cd ~/frappe-bench || exit

sed -i 's/watch:/# watch:/g' Procfile
sed -i 's/schedule:/# schedule:/g' Procfile
sed -i 's/socketio:/# socketio:/g' Procfile
sed -i 's/redis_socketio:/# redis_socketio:/g' Procfile

# ERPNext's supplier portal build uses Frappe's Studio frontend dependencies.
yarn --cwd apps/frappe/studio/frontend install --frozen-lockfile

bench get-app payments --branch "${branchtoclone}"
bench get-app https://github.com/frappe/erpnext --branch "${branchtoclone}"
bench get-app healthcare "${GITHUB_WORKSPACE}"

bench setup requirements --dev
CI=Yes bench build --app frappe &

bench start &> bench_run_logs.txt &

bench --site test_site reinstall --yes

bench --verbose --site test_site install-app healthcare


