//! What the widgets of a session may ask their gateway. A request is a method and a path below
//! `/api/sessions/{name}`, and only the routes listed here can be made from one.

use std::time::Duration;

use reqwest::Method;
use serde::Serialize;
use serde_json::Value;
use url::Url;

use crate::error::Error;
use crate::gateway::{Answer, Gateway};

const TIMEOUT: Duration = Duration::from_secs(30);

/// A request about one session, which [`PanelRequest::parse`] allowed.
#[derive(Clone, Debug, PartialEq)]
pub struct PanelRequest {
    method: Method,
    route: Vec<String>,
    query: Vec<(String, String)>,
}

/// An answer with its status, so a widget sees a conflict and what the gateway holds now.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct PanelAnswer {
    pub status: u16,
    pub data: Value,
}

impl PanelRequest {
    /// `None` for anything that isn't one of these, so a path never names another session or gateway:
    ///
    /// | Method | Path | Query |
    /// |---|---|---|
    /// | `GET`, `PUT`, `PATCH` | `/widgets/{id}` | `scope`, `type`, `limit` |
    /// | `GET`, `PUT` | `/notes` | |
    /// | `GET` | `/events` | `limit` |
    /// | `GET` | `/git` | |
    /// | `GET` | `/meta` | |
    /// | `POST` | `/work` | |
    pub fn parse(method: &str, path: &str) -> Option<Self> {
        let method = Method::from_bytes(method.as_bytes()).ok()?;
        let (route, query) = path.split_once('?').unwrap_or((path, ""));
        let route: Vec<&str> = route.strip_prefix('/')?.split('/').collect();
        let keys = allowed_query(&method, &route)?;
        Some(Self {
            query: pairs(query, keys)?,
            route: route.into_iter().map(str::to_owned).collect(),
            method,
        })
    }
}

/// The query keys the route takes, or `None` when the route isn't listed for the method.
fn allowed_query(method: &Method, route: &[&str]) -> Option<&'static [&'static str]> {
    let read = *method == Method::GET;
    let put = *method == Method::PUT;
    match route {
        ["widgets", id] if is_word(id) && (read || put || *method == Method::PATCH) => {
            Some(if read {
                &["scope", "type", "limit"]
            } else {
                &[]
            })
        }
        ["notes"] if read || put => Some(&[]),
        ["events"] if read => Some(&["limit"]),
        ["git" | "meta"] if read => Some(&[]),
        ["work"] if *method == Method::POST => Some(&[]),
        _ => None,
    }
}

/// The pairs of QUERY, or `None` when one has another key or a value that isn't a plain word.
fn pairs(query: &str, keys: &[&str]) -> Option<Vec<(String, String)>> {
    let pair = |part: &str| {
        let (key, value) = part.split_once('=')?;
        // A value can list several words, as `type` does.
        let is_allowed = keys.contains(&key) && value.split(',').all(is_word);
        is_allowed.then(|| (key.to_owned(), value.to_owned()))
    };
    let parts = query.split('&').filter(|part| !part.is_empty());
    parts.map(pair).collect()
}

fn is_word(text: &str) -> bool {
    let plain = |c: char| c.is_ascii_alphanumeric() || c == '-' || c == '_';
    !text.is_empty() && text.chars().all(plain)
}

impl Gateway {
    /// Makes REQUEST about the session NAME, with BODY for one that writes.
    pub async fn panel(
        &self,
        name: &str,
        request: &PanelRequest,
        body: Option<&Value>,
    ) -> Result<PanelAnswer, Error> {
        let url = self.panel_url(name, request)?;
        let body = body.filter(|_| request.method != Method::GET);
        let answer = self
            .send(request.method.clone(), url, body, TIMEOUT)
            .await?;
        passed_on(answer)
    }

    /// The names of the widget scripts that the gateway's dashboard loads.
    pub async fn widget_scripts(&self) -> Result<Vec<String>, Error> {
        let url = self.url(&["api", "widgets"])?;
        let answer = passed_on(self.send(Method::GET, url, None, TIMEOUT).await?)?;
        serde_json::from_value(succeeded(answer)?).map_err(|_| Error::NotAGateway)
    }

    /// The user's default widget layout for each level, `{}` when none is saved. The other settings
    /// stay here.
    pub async fn default_widget_layouts(&self) -> Result<Value, Error> {
        let url = self.url(&["api", "settings"])?;
        let answer = passed_on(self.send(Method::GET, url, None, TIMEOUT).await?)?;
        let mut settings = succeeded(answer)?;
        let layouts = settings
            .pointer_mut("/hidden/widgets.layout")
            .map(Value::take);
        Ok(layouts.unwrap_or_else(|| Value::Object(Default::default())))
    }

    fn panel_url(&self, name: &str, request: &PanelRequest) -> Result<Url, Error> {
        let route = request.route.iter().map(String::as_str);
        let segments: Vec<&str> = ["api", "sessions", name].into_iter().chain(route).collect();
        let mut url = self.url(&segments)?;
        if !request.query.is_empty() {
            url.query_pairs_mut().extend_pairs(&request.query);
        }
        Ok(url)
    }
}

/// The answer as it came, unless it isn't one of the API.
fn passed_on(answer: Answer) -> Result<PanelAnswer, Error> {
    let status = answer.status;
    let data = serde_json::from_str(&answer.body);
    match status {
        200..=299 => Ok(PanelAnswer {
            status,
            data: data.map_err(|_| Error::NotAGateway)?,
        }),
        300..=399 => Err(Error::from_answer(status, &answer.body)),
        _ => Ok(PanelAnswer {
            status,
            data: data.unwrap_or_else(|_| Value::Object(Default::default())),
        }),
    }
}

fn succeeded(answer: PanelAnswer) -> Result<Value, Error> {
    match answer.status {
        200..=299 => Ok(answer.data),
        status => Err(Error::from_answer(status, &answer.data.to_string())),
    }
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;
    use crate::testing::serve;

    fn parsed(method: &str, path: &str) -> PanelRequest {
        PanelRequest::parse(method, path).unwrap_or_else(|| panic!("{method} {path}"))
    }

    #[test]
    fn the_listed_routes_are_allowed() {
        for (method, path) in [
            ("GET", "/widgets/needs"),
            (
                "GET",
                "/widgets/journal?scope=subtree&limit=0&type=note,link",
            ),
            ("PUT", "/widgets/todo"),
            ("PATCH", "/widgets/needs"),
            ("GET", "/notes"),
            ("PUT", "/notes"),
            ("GET", "/events?limit=200"),
            ("GET", "/git"),
            ("GET", "/meta"),
            ("POST", "/work"),
        ] {
            assert!(
                PanelRequest::parse(method, path).is_some(),
                "{method} {path}"
            );
        }
    }

    #[test]
    fn everything_else_is_refused() {
        for (method, path) in [
            // Another session, another gateway, or a way up.
            ("GET", "/api/sessions/other/notes"),
            ("GET", "/../other/notes"),
            ("GET", "/widgets/.."),
            ("GET", "/widgets/%2e%2e"),
            ("GET", "/widgets/a/../../other"),
            ("GET", "//other.example.com/notes"),
            ("GET", "https://other.example.com/notes"),
            ("GET", "notes"),
            ("GET", "/notes/"),
            ("GET", "/notes#fragment"),
            // Routes and methods that no widget of the panel needs.
            ("DELETE", "/widgets/needs"),
            ("POST", "/widgets/needs"),
            ("POST", "/notes"),
            ("PATCH", "/meta"),
            ("PUT", "/meta"),
            ("POST", "/input"),
            ("POST", "/messages"),
            ("GET", "/widgets"),
            ("GET", "/settings"),
            ("GET", ""),
            // Queries that the route doesn't take.
            ("GET", "/notes?limit=1"),
            ("PATCH", "/widgets/needs?scope=subtree"),
            ("GET", "/events?limit=1&viewer=a"),
            ("GET", "/events?limit="),
            ("GET", "/events?limit"),
            ("GET", "/events?limit=1/.."),
            ("GET", "/events?limit=1,,2"),
            ("get", "/notes"),
        ] {
            assert_eq!(PanelRequest::parse(method, path), None, "{method} {path}");
        }
    }

    #[tokio::test]
    async fn a_request_goes_below_the_session_with_its_query_and_body() {
        let ok = || (200, "{}".to_owned());
        let server = serve(vec![ok(), ok()]).await;
        let events = parsed("GET", "/events?limit=5");
        let gateway = &server.gateway;
        gateway
            .panel("a b", &events, Some(&json!(1)))
            .await
            .unwrap();
        let body = json!({"content": "x", "base_version": "v1"});
        let notes = parsed("PUT", "/notes");
        gateway.panel("a b", &notes, Some(&body)).await.unwrap();
        let requests = server.requests().await;
        assert!(requests[0].starts_with("GET /api/sessions/a%20b/events?limit=5 HTTP/1.1"));
        assert!(requests[0].ends_with("\r\n\r\n"), "a read has no body");
        assert!(requests[1].starts_with("PUT /api/sessions/a%20b/notes HTTP/1.1"));
        assert!(requests[1].ends_with(&body.to_string()));
    }

    #[tokio::test]
    async fn a_conflict_keeps_its_status_and_what_the_gateway_holds() {
        let held = json!({"error": "notes changed", "content": "newer", "version": "v2"});
        let server = serve(vec![(409, held.to_string())]).await;
        let notes = parsed("PUT", "/notes");
        let answer = server.gateway.panel("a", &notes, None).await.unwrap();
        assert_eq!(answer.status, 409);
        assert_eq!(answer.data, held);
    }

    #[tokio::test]
    async fn a_web_page_is_no_answer_and_a_name_is_no_path() {
        let server = serve(vec![(200, "<html>".to_owned())]).await;
        let notes = parsed("GET", "/notes");
        let answer = server.gateway.panel("a", &notes, None).await;
        assert_eq!(answer, Err(Error::NotAGateway));
        let up = server.gateway.panel("..", &notes, None).await;
        assert!(matches!(up, Err(Error::Invalid { .. })));
    }

    #[tokio::test]
    async fn only_the_widget_layouts_come_out_of_the_settings() {
        let settings = json!({"hidden": {"widgets.layout": {"pm": 1}, "other": 2}, "more": 3});
        let server = serve(vec![
            (200, settings.to_string()),
            (200, "{}".to_owned()),
            (200, "[]".to_owned()),
            (200, json!({"hidden": 3}).to_string()),
            (200, json!(["05-needs.js"]).to_string()),
        ])
        .await;
        let gateway = &server.gateway;
        assert_eq!(
            gateway.default_widget_layouts().await.unwrap(),
            json!({"pm": 1})
        );
        for _ in ["nothing saved", "not an object", "no object under hidden"] {
            assert_eq!(gateway.default_widget_layouts().await.unwrap(), json!({}));
        }
        assert_eq!(gateway.widget_scripts().await.unwrap(), ["05-needs.js"]);
    }
}
