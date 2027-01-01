"""The landing page at `/`: the front door for people and agents."""

import re

from fastapi.testclient import TestClient

from shared_goals_instance.app import create_app


def _client() -> TestClient:
    return TestClient(create_app(database_url="sqlite:///:memory:"))


def test_the_root_answers_a_short_page_with_links():
    with _client() as client:
        response = client.get("/")

    assert response.status_code == 200
    assert "Shared Goals" in response.text
    assert "text/html" in response.headers["content-type"]
    links = re.findall(r'href="([^"]+)"', response.text)
    assert "https://github.com/shared-goals/skill" in links
    assert "/docs" in links


def test_the_root_names_the_next_step_for_a_person_and_an_agent():
    with _client() as client:
        page = client.get("/").text

    # A person arrives with a browser, an agent arrives and reads: both must
    # find the guide named as the first step.
    assert "guide" in page.lower()
    assert "agent" in page.lower()


def test_the_root_is_a_dashboard_of_the_instance():
    with _client() as client:
        page = client.get("/").text

    # The happy-moments graph with its total, and the public goals list,
    # are fed by the public stats feed the page fetches on load.
    assert 'id="happy-total"' in page
    assert 'id="happy-chart"' in page
    assert 'id="public-goals"' in page
    assert "/api/v1/public/stats" in page
    # A fresh instance starts the graph at zero.
    assert "0" in page


def test_the_root_shows_the_spheres_of_the_happy_moments():
    with _client() as client:
        page = client.get("/").text

    # A pie over the four spheres: each sector's area is the share of happy
    # moments bound to that sphere through the contracts that carry it.
    assert 'id="spheres"' in page
    assert 'id="sphere-pie"' in page
    assert 'id="sphere-legend"' in page
    assert "stats.spheres" in page
    # The two graphs sit in one row on a normal page: both are plain cards,
    # only the text sections span the full width.
    assert '<section class="card" id="happy-card">' in page
    assert '<section class="card" id="spheres">' in page
    assert 'class="card wide" id="join"' in page


def test_the_root_invites_the_visitor_to_join():
    with _client() as client:
        page = client.get("/").text

    # The short people part: ask for a key, send the install text to your
    # agent, ask it to explain and follow the instructions. The receipt is
    # the same four lines the skill guide teaches agents to expect; the
    # instance address is filled in from the page itself, never hardcoded.
    assert 'id="join"' in page
    assert "install-text" in page
    assert "location.origin" in page
    assert "https://github.com/shared-goals/skill#for-agents" in page
    assert "key-request" in page


def test_public_goals_render_joined_members_and_partner_connectors():
    with _client() as client:
        page = client.get("/").text

    assert 'id="public-goals"' in page
    assert "goal.joined_members" in page
    assert "goal.partners" in page
    assert "p.subscribers" in page
    assert "subscriber" in page
    assert 'id="connectors"' not in page
