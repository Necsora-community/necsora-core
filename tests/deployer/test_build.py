from necsora_core.deployer.compose import find_build


def test_build_section_of_the_component_compose(tmp_path):
    (tmp_path / "docker-compose.yaml").write_text(
        "services:\n  gym:\n    build:\n      context: .\n      dockerfile: backend/Dockerfile\n"
        "  db:\n    image: postgres:17-alpine\n"
    )
    assert find_build(tmp_path, "gym") == {
        "context": str(tmp_path.resolve()),
        "dockerfile": "backend/Dockerfile",
    }


def test_short_build_form_and_single_service_without_matching_name(tmp_path):
    (tmp_path / "docker-compose.yaml").write_text("services:\n  app:\n    build: ./src\n")
    assert find_build(tmp_path, "gym") == {"context": str((tmp_path / "src").resolve())}


def test_service_named_like_the_component_wins(tmp_path):
    (tmp_path / "docker-compose.yaml").write_text(
        "services:\n  worker:\n    build: ./w\n  gym:\n    build: ./g\n"
    )
    assert find_build(tmp_path, "gym")["context"].endswith("/g")


def test_root_dockerfile_is_the_fallback(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM scratch\n")
    assert find_build(tmp_path, "gym") == {"context": str(tmp_path.resolve())}


def test_nothing_to_build(tmp_path):
    assert find_build(tmp_path, "gym") is None
