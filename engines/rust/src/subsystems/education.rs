//! Education: skills per resident and topic, lessons, practice and forgetting.
//!
//! Mirrors `engines/python/src/anga_python/subsystems/education.py`. Skill
//! levels are `0..=1000`; a lesson moves each active learner towards the
//! teacher's level (never above it), practice raises the share of the gap
//! transferred and idle skills decay every `forget_every` ticks.

use std::collections::BTreeSet;

use serde_json::{Value, json};

use super::{
    Context, Outcome, ScenarioInfo, Subsystem, SubsystemError, SubsystemResult, bounded,
    get_i64, get_str, object, only_keys, valid_id,
};

const DEFAULTS: [(&str, i64, i64, i64); 7] = [
    ("rate", 25, 1, 100),
    ("practice_bonus", 5, 0, 50),
    ("practice_cap", 4, 0, 20),
    ("max_gain", 150, 1, 1000),
    ("attention", 1000, 0, 1000),
    ("forget_every", 24, 1, 10_000),
    ("forget_amount", 20, 0, 1000),
];
const MAX_TOPICS: usize = 16;
const MAX_LEARNERS: usize = 16;
const MAX_FEE: i64 = 1_000_000;

pub struct Education;

#[derive(Clone)]
struct Skill {
    agent: String,
    topic: String,
    level: i64,
    practice: i64,
    last_tick: i64,
}

struct State {
    lessons: i64,
    skills: Vec<Skill>,
}

impl State {
    fn parse(value: &Value) -> SubsystemResult<Self> {
        let skills = value
            .get("skills")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?
            .iter()
            .map(|item| {
                Ok(Skill {
                    agent: get_str(item, "agent")?,
                    topic: get_str(item, "topic")?,
                    level: get_i64(item, "level")?,
                    practice: get_i64(item, "practice")?,
                    last_tick: get_i64(item, "last_tick")?,
                })
            })
            .collect::<SubsystemResult<Vec<_>>>()?;
        Ok(Self {
            lessons: get_i64(value, "lessons")?,
            skills,
        })
    }

    fn value(&self) -> Value {
        let skills: Vec<Value> = self
            .skills
            .iter()
            .map(|skill| {
                json!({
                    "agent": skill.agent,
                    "topic": skill.topic,
                    "level": skill.level,
                    "practice": skill.practice,
                    "last_tick": skill.last_tick,
                })
            })
            .collect();
        json!({"lessons": self.lessons, "skills": skills})
    }

    fn position(&self, agent: &str, topic: &str) -> Option<usize> {
        self.skills
            .iter()
            .position(|skill| skill.agent == agent && skill.topic == topic)
    }

    fn ensure(&mut self, agent: &str, topic: &str) -> usize {
        if let Some(index) = self.position(agent, topic) {
            return index;
        }
        self.skills.push(Skill {
            agent: agent.to_string(),
            topic: topic.to_string(),
            level: 0,
            practice: 0,
            last_tick: 0,
        });
        self.skills
            .sort_by(|a, b| (&a.agent, &a.topic).cmp(&(&b.agent, &b.topic)));
        self.position(agent, topic).unwrap_or(0)
    }
}

fn setting(config: &Value, key: &str) -> SubsystemResult<i64> {
    get_i64(config, key)
}

fn memory(
    memory_id: String,
    agent: &str,
    kind: &str,
    text: String,
    event_id: &str,
    importance: i64,
    affect: i64,
) -> Value {
    json!({
        "type": "memory",
        "agent": agent,
        "memory_id": memory_id,
        "kind": kind,
        "text": text,
        "source": "direct",
        "evidence": [event_id],
        "importance": importance,
        "affect": affect,
        "pinned": false,
    })
}

impl Education {
    fn lesson(
        &self,
        state: &Value,
        config: &Value,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        let mut next = State::parse(state)?;
        let event_id = get_str(event, "id")?;
        let teacher = get_str(event, "teacher")?;
        let topic = get_str(event, "topic")?;
        let fee = event.get("fee").and_then(Value::as_i64).unwrap_or(0);
        let mut learners: Vec<String> = event
            .get("learners")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?
            .iter()
            .map(|item| item.as_str().map(str::to_string).ok_or(SubsystemError))
            .collect::<SubsystemResult<_>>()?;
        learners.sort();
        let teacher_active = ctx.is_active(&teacher);
        let attending: Vec<String> = learners
            .iter()
            .filter(|learner| teacher_active && ctx.is_active(learner))
            .cloned()
            .collect();
        let skipped: Vec<String> = learners
            .iter()
            .filter(|learner| !attending.contains(learner))
            .cloned()
            .collect();
        let teacher_level = next
            .position(&teacher, &topic)
            .map_or(0, |index| next.skills[index].level);
        let rate = setting(config, "rate")?;
        let practice_bonus = setting(config, "practice_bonus")?;
        let practice_cap = setting(config, "practice_cap")?;
        let max_gain = setting(config, "max_gain")?;
        let attention = setting(config, "attention")?;
        let mut gains: Vec<Value> = Vec::new();
        let mut effects: Vec<Value> = Vec::new();
        if !attending.is_empty() {
            next.lessons += 1;
            if let Some(index) = next.position(&teacher, &topic) {
                next.skills[index].last_tick = ctx.tick;
            }
            effects.push(memory(
                format!("{event_id}_{teacher}"),
                &teacher,
                "episodic",
                format!("I taught {topic} to {}.", attending.join(", ")),
                &event_id,
                500,
                200,
            ));
        }
        for learner in &attending {
            let index = next.ensure(learner, &topic);
            let before = next.skills[index].level;
            let practice = next.skills[index].practice;
            let gap = teacher_level - before;
            let mut gain = 0;
            let mut distracted = false;
            if gap > 0 {
                let share = rate + practice.min(practice_cap) * practice_bonus;
                gain = (gap * share / 100).max(1).min(max_gain).min(gap);
                distracted =
                    !ctx.chance(&format!("education:{event_id}:{learner}"), attention)?;
                if distracted {
                    gain /= 2;
                }
            }
            let skill = &mut next.skills[index];
            skill.level = before + gain;
            skill.practice = practice + 1;
            skill.last_tick = ctx.tick;
            gains.push(json!({
                "agent": learner,
                "before": before,
                "after": before + gain,
                "distracted": distracted,
            }));
            if fee > 0 {
                effects.push(json!({
                    "type": "transfer",
                    "from": learner,
                    "to": teacher,
                    "amount": fee,
                }));
            }
            let focus = if distracted {
                "but lost focus"
            } else {
                "and kept up"
            };
            let learner_memory = format!("{event_id}_{learner}");
            effects.push(memory(
                learner_memory.clone(),
                learner,
                "procedural",
                format!(
                    "I studied {topic} with {teacher} {focus}; my skill is {}/1000.",
                    before + gain
                ),
                &event_id,
                600,
                300,
            ));
            effects.push(json!({
                "type": "relationship",
                "agent": learner,
                "target": teacher,
                "trust": 50,
                "affection": 30,
                "attraction": 0,
                "evidence_memory_id": learner_memory,
            }));
        }
        let mut visible: BTreeSet<String> = learners.iter().cloned().collect();
        visible.insert(teacher.clone());
        let derived = json!({
            "id": format!("{event_id}_progress"),
            "kind": "education.progress",
            "tick": ctx.tick,
            "lesson_id": event_id,
            "teacher": teacher,
            "topic": topic,
            "teacher_level": teacher_level,
            "gains": gains,
            "skipped": skipped,
            "visible_to": visible.into_iter().collect::<Vec<_>>(),
        });
        Ok(Outcome {
            state: next.value(),
            events: vec![derived],
            effects,
        })
    }

    fn practice(&self, state: &Value, event: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let mut next = State::parse(state)?;
        let agent = get_str(event, "agent")?;
        if !ctx.is_active(&agent) {
            return Ok(Outcome::unchanged(next.value()));
        }
        let topic = get_str(event, "topic")?;
        let event_id = get_str(event, "id")?;
        let index = next.ensure(&agent, &topic);
        let skill = &mut next.skills[index];
        skill.practice += 1;
        skill.last_tick = ctx.tick;
        let level = skill.level;
        let effect = memory(
            format!("{event_id}_{agent}"),
            &agent,
            "procedural",
            format!("I practised {topic} on my own; my skill is {level}/1000."),
            &event_id,
            300,
            100,
        );
        Ok(Outcome {
            state: next.value(),
            events: Vec::new(),
            effects: vec![effect],
        })
    }
}

impl Subsystem for Education {
    fn name(&self) -> &'static str {
        "education"
    }

    fn event_kinds(&self) -> &'static [&'static str] {
        &["lesson", "practice"]
    }

    fn validate_config(&self, config: &Value, info: &ScenarioInfo) -> SubsystemResult<Value> {
        let raw = object(config)?;
        let mut allowed = vec!["topics", "skills"];
        allowed.extend(DEFAULTS.iter().map(|(key, ..)| *key));
        only_keys(raw, &allowed)?;
        let topics_raw = raw
            .get("topics")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?;
        if topics_raw.is_empty() || topics_raw.len() > MAX_TOPICS {
            return Err(SubsystemError);
        }
        let mut topics: Vec<String> = Vec::new();
        for topic in topics_raw {
            let topic = topic.as_str().ok_or(SubsystemError)?;
            if !valid_id(topic) || topics.iter().any(|item| item == topic) {
                return Err(SubsystemError);
            }
            topics.push(topic.to_string());
        }
        let skills_raw = match raw.get("skills") {
            None => Vec::new(),
            Some(Value::Array(items)) if items.len() <= 1024 => items.clone(),
            Some(_) => return Err(SubsystemError),
        };
        let mut skills: Vec<(String, String, i64)> = Vec::new();
        for item in &skills_raw {
            let item = object(item)?;
            only_keys(item, &["agent", "topic", "level"])?;
            let agent = item.get("agent");
            let topic = item.get("topic").and_then(Value::as_str);
            let Some(topic) = topic.filter(|topic| topics.iter().any(|item| item == topic))
            else {
                return Err(SubsystemError);
            };
            if !info.known(agent) {
                return Err(SubsystemError);
            }
            let agent = agent.and_then(Value::as_str).ok_or(SubsystemError)?;
            if skills.iter().any(|(a, t, _)| a == agent && t == topic) {
                return Err(SubsystemError);
            }
            let level = bounded(item.get("level"), None, 0, 1000)?;
            skills.push((agent.to_string(), topic.to_string(), level));
        }
        topics.sort();
        skills.sort_by(|a, b| (&a.0, &a.1).cmp(&(&b.0, &b.1)));
        let mut normalized = serde_json::Map::new();
        normalized.insert("topics".to_string(), json!(topics));
        normalized.insert(
            "skills".to_string(),
            Value::Array(
                skills
                    .into_iter()
                    .map(|(agent, topic, level)| {
                        json!({"agent": agent, "topic": topic, "level": level})
                    })
                    .collect(),
            ),
        );
        for (key, default, min, max) in DEFAULTS {
            normalized.insert(
                key.to_string(),
                json!(bounded(raw.get(key), Some(default), min, max)?),
            );
        }
        Ok(Value::Object(normalized))
    }

    fn initial_state(&self, config: &Value, _info: &ScenarioInfo) -> SubsystemResult<Value> {
        let skills: Vec<Value> = config
            .get("skills")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?
            .iter()
            .map(|item| {
                json!({
                    "agent": item["agent"],
                    "topic": item["topic"],
                    "level": item["level"],
                    "practice": 0,
                    "last_tick": 0,
                })
            })
            .collect();
        Ok(json!({"lessons": 0, "skills": skills}))
    }

    fn validate_event(
        &self,
        kind: &str,
        event: &Value,
        config: &Value,
        info: &ScenarioInfo,
    ) -> SubsystemResult<()> {
        let topics = config
            .get("topics")
            .and_then(Value::as_array)
            .ok_or(SubsystemError)?;
        let topic = event.get("topic").ok_or(SubsystemError)?;
        if !topics.contains(topic) {
            return Err(SubsystemError);
        }
        let involved: Vec<Value> = match kind {
            "lesson" => {
                let teacher = event.get("teacher");
                if !info.known(teacher) {
                    return Err(SubsystemError);
                }
                let learners = event
                    .get("learners")
                    .and_then(Value::as_array)
                    .ok_or(SubsystemError)?;
                let unique: BTreeSet<String> = learners.iter().map(Value::to_string).collect();
                if learners.is_empty()
                    || learners.len() > MAX_LEARNERS
                    || unique.len() != learners.len()
                    || learners
                        .iter()
                        .any(|item| !info.known(Some(item)) || Some(item) == teacher)
                {
                    return Err(SubsystemError);
                }
                if event.get("fee").is_some() {
                    bounded(event.get("fee"), None, 0, MAX_FEE)?;
                }
                let mut involved = vec![teacher.cloned().unwrap_or(Value::Null)];
                involved.extend(learners.iter().cloned());
                involved
            }
            "practice" => {
                let agent = event.get("agent");
                if !info.known(agent) {
                    return Err(SubsystemError);
                }
                vec![agent.cloned().unwrap_or(Value::Null)]
            }
            _ => return Err(SubsystemError),
        };
        // Lesson memories cite the event as evidence, so every participant
        // must perceive it.
        if let Some(visible) = event.get("visible_to").and_then(Value::as_array)
            && involved.iter().any(|item| !visible.contains(item))
        {
            return Err(SubsystemError);
        }
        Ok(())
    }

    fn apply_event(
        &self,
        state: &Value,
        config: &Value,
        kind: &str,
        event: &Value,
        ctx: &Context,
    ) -> SubsystemResult<Outcome> {
        match kind {
            "lesson" => self.lesson(state, config, event, ctx),
            "practice" => self.practice(state, event, ctx),
            _ => Err(SubsystemError),
        }
    }

    fn step(&self, state: &Value, config: &Value, ctx: &Context) -> SubsystemResult<Outcome> {
        let mut next = State::parse(state)?;
        let forget_every = setting(config, "forget_every")?;
        let forget_amount = setting(config, "forget_amount")?;
        let mut losses: Vec<Value> = Vec::new();
        let mut visible: BTreeSet<String> = BTreeSet::new();
        if forget_amount > 0 {
            for skill in &mut next.skills {
                let idle = ctx.tick - skill.last_tick;
                if skill.level <= 0
                    || idle <= 0
                    || idle % forget_every != 0
                    || !ctx.is_active(&skill.agent)
                {
                    continue;
                }
                let before = skill.level;
                skill.level = (before - forget_amount).max(0);
                visible.insert(skill.agent.clone());
                losses.push(json!({
                    "agent": skill.agent,
                    "topic": skill.topic,
                    "before": before,
                    "after": skill.level,
                }));
            }
        }
        if losses.is_empty() {
            return Ok(Outcome::unchanged(next.value()));
        }
        let derived = json!({
            "id": format!("education_forgot_{}", ctx.tick),
            "kind": "education.forgot",
            "tick": ctx.tick,
            "losses": losses,
            "visible_to": visible.into_iter().collect::<Vec<_>>(),
        });
        Ok(Outcome {
            state: next.value(),
            events: vec![derived],
            effects: Vec::new(),
        })
    }
}
