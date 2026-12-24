def test_hello_world(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.json() == {"message": "Hello, World!"}


def test_health_is_liveness_only(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_reports_database_up(client):
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "up"}


def test_create_and_list_greetings(client):
    created = client.post("/greetings", json={"name": "  Ada  "})
    assert created.status_code == 201
    body = created.json()
    assert body["name"] == "Ada"
    assert isinstance(body["id"], int)

    listed = client.get("/greetings")
    assert listed.status_code == 200
    assert [g["id"] for g in listed.json()] == [body["id"]]


def test_list_is_newest_first(client):
    first = client.post("/greetings", json={"name": "first"}).json()
    second = client.post("/greetings", json={"name": "second"}).json()
    ids = [g["id"] for g in client.get("/greetings").json()]
    assert ids == [second["id"], first["id"]]


def test_blank_name_is_rejected(client):
    response = client.post("/greetings", json={"name": ""})
    assert response.status_code == 422


def test_name_longer_than_column_is_rejected(client):
    response = client.post("/greetings", json={"name": "x" * 101})
    assert response.status_code == 422


def test_limit_out_of_range_is_rejected(client):
    assert client.get("/greetings?limit=0").status_code == 422
    assert client.get("/greetings?limit=101").status_code == 422


def test_unknown_route_returns_404(client):
    assert client.get("/does-not-exist").status_code == 404
