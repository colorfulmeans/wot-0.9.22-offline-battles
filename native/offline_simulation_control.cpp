#include "offline_simulation_control.h"
#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace offline_simulation {
namespace control {
namespace {
constexpr double pi = 3.1415926535897932384626433832795;
double clamp(double x, double a, double b) {
  return std::max(a, std::min(b, x));
}
double angle(double a, double b) {
  double x = a - b;
  while (x > pi)
    x -= 2 * pi;
  while (x < -pi)
    x += 2 * pi;
  return x;
}
double distance(const Point &a, const Point &b) {
  double x = a[0] - b[0], z = a[2] - b[2];
  return std::sqrt(x * x + z * z);
}
bool legacy_less(const ActorKey &a, const ActorKey &b) {
  return a.kind != b.kind ? a.kind == ActorKind::Bot : a.id < b.id;
}
double camouflage(const Detection &d, double foliage) {
  double value = ((d.moving ? d.camo_moving : d.camo_still) + d.additive) *
                 std::max(0., d.multiplier);
  if (d.fired)
    value *= clamp(d.shot_factor, 0., 1.);
  return clamp(value + clamp(foliage, 0., .6), 0., .95);
}
double detect_distance(const Detection &d, double foliage) {
  double view = std::max(50., d.view);
  return clamp(view - (view - 50.) * camouflage(d, foliage), 50., 445.);
}
bool radio_link(const ActorMemory &a, double ar, const ActorMemory &b,
                double br) {
  double squared = 0.;
  for (int i = 0; i < 3; ++i) {
    double d = a.sample.pose.position[i] - b.sample.pose.position[i];
    squared += d * d;
  }
  double reach = std::max(0., ar) + std::max(0., br);
  return ar > 0. && br > 0. && squared <= reach * reach;
}
} // namespace
bool PairKey::operator<(const PairKey &b) const {
  return observer != b.observer ? legacy_less(observer, b.observer)
                                : legacy_less(target, b.target);
}
void ObserverOrder::insert_clean(const ActorKey &key, std::uint64_t hash) {
  std::size_t mask = slots_.size() - 1,
              i = static_cast<std::size_t>(hash) & mask;
  std::uint64_t perturb = hash;
  while (slots_[i].state == 1) {
    i = (i * 5 + 1 + perturb) & mask;
    perturb >>= 5;
  }
  slots_[i].state = 1;
  slots_[i].key = key;
  slots_[i].hash = hash;
  ++used_;
  ++fill_;
}
void ObserverOrder::add(const ActorKey &key, std::int64_t signed_hash) {
  std::uint64_t hash = sizeof(void *) == 4
                           ? static_cast<std::uint32_t>(signed_hash)
                           : static_cast<std::uint64_t>(signed_hash);
  std::size_t mask = slots_.size() - 1,
              i = static_cast<std::size_t>(hash) & mask, free = slots_.size();
  std::uint64_t perturb = hash;
  while (slots_[i].state) {
    if (slots_[i].state == 1 && slots_[i].key == key)
      return;
    if (slots_[i].state == 2 && free == slots_.size())
      free = i;
    i = (i * 5 + 1 + perturb) & mask;
    perturb >>= 5;
  }
  if (free != slots_.size())
    i = free;
  else
    ++fill_;
  slots_[i].state = 1;
  slots_[i].key = key;
  slots_[i].hash = hash;
  ++used_;
  if (fill_ * 3 >= slots_.size() * 2) {
    auto old = std::move(slots_);
    std::size_t n = 8;
    while (n <= used_ * 4)
      n *= 2;
    slots_ = std::vector<Slot>(n);
    used_ = fill_ = 0;
    for (const auto &slot : old)
      if (slot.state == 1)
        insert_clean(slot.key, slot.hash);
  }
}
void ObserverOrder::erase(const ActorKey &key) {
  for (auto &s : slots_)
    if (s.state == 1 && s.key == key) {
      s.state = 2;
      --used_;
      return;
    }
}
std::vector<ActorKey> ObserverOrder::keys() const {
  std::vector<ActorKey> r;
  for (const auto &s : slots_)
    if (s.state == 1)
      r.push_back(s.key);
  return r;
}
void ObserverOrder::restore(const std::vector<Slot> &slots) {
  if (slots.size() < 8 || (slots.size() & (slots.size() - 1)))
    throw std::invalid_argument("observer table size");
  std::size_t used = 0, fill = 0;
  std::set<ActorKey> seen;
  for (const auto &slot : slots) {
    if (slot.state < 0 || slot.state > 2)
      throw std::invalid_argument("observer table state");
    if (slot.state)
      ++fill;
    if (slot.state == 1) {
      if (!seen.insert(slot.key).second)
        throw std::invalid_argument("observer duplicate");
      ++used;
    }
  }
  if (fill == slots.size())
    throw std::invalid_argument("observer table full");
  slots_ = slots;
  used_ = used;
  fill_ = fill;
}
std::vector<RadioActor> Store::radio_actors() const {
  std::vector<RadioActor> result;
  for (const auto &entry : radio_ranges_) {
    const auto &a = actors_.at(entry.first);
    bool active = a.source_still && a.config.view_delay >= 0. &&
                  now_ - a.source_still_since >= a.config.view_delay;
    result.push_back({entry.first, a.config.team,
                      radio_positions_.at(entry.first), entry.second,
                      a.config.relay,
                      active ? a.config.view_still : a.config.view_moving});
  }
  return result;
}
PerceptionSnapshot Store::snapshot() const {
  if (frame_open_)
    throw std::logic_error("snapshot while control frame open");
  PerceptionSnapshot result;
  result.actors = actors_;
  result.observations = observations_;
  result.observer_slots = observer_order_.slots();
  result.visibility = visibility_;
  result.team_spots = team_spots_;
  result.waiting = waiting_;
  result.radio = radio_actors();
  result.now = now_;
  return result;
}
void Store::restore(const PerceptionSnapshot &snapshot) {
  if (frame_open_)
    throw std::logic_error("restore while control frame open");
  for (const auto &entry : snapshot.actors)
    if (!actors_.count(entry.first))
      throw std::invalid_argument("restore missing descriptor");
  ObserverOrder order;
  order.restore(snapshot.observer_slots);
  for (const auto &entry : snapshot.actors) {
    auto config = actors_.at(entry.first).config;
    actors_[entry.first] = entry.second;
    actors_[entry.first].config = config;
  }
  observations_ = snapshot.observations;
  observer_order_ = order;
  visibility_ = snapshot.visibility;
  team_spots_ = snapshot.team_spots;
  waiting_ = snapshot.waiting;
  now_ = snapshot.now;
  radio_ranges_.clear();
  radio_positions_.clear();
  for (const auto &row : snapshot.radio) {
    radio_ranges_[row.key] = row.range;
    radio_positions_[row.key] = row.position;
  }
  // Old asynchronous preparation belongs to its old authority lifetime. The
  // next fair cohort resubmits it; completed sampled observations are retained.
  inflight_.clear();
}
void Store::note_source_stillness(const ActorKey &key, double now,
                                  double speed) {
  auto &a = actors_.at(key);
  if (std::abs(speed) > .5)
    a.source_still = false;
  else if (!a.source_still) {
    a.source_still = true;
    a.source_still_since = now;
  }
}
void Store::configure(const std::vector<ActorConfig> &rows) {
  for (const auto &row : rows) {
    if (row.key.id <= 0 || row.team < 1 || row.team > 2 || row.slot < 0 ||
        row.slot > 14)
      throw std::invalid_argument("actor config");
    actors_[row.key].config = row;
  }
}
void Store::update(const std::vector<ActorSample> &rows) {
  for (const auto &row : rows) {
    auto it = actors_.find(row.key);
    if (it == actors_.end())
      throw std::invalid_argument("unconfigured actor");
    it->second.sample = row;
    it->second.has_sample = true;
  }
}
void Store::forget(const ActorKey &key) {
  actors_.erase(key);
  observations_.erase(key);
  observer_order_.erase(key);
  radio_ranges_.erase(key);
  for (auto i = visibility_.begin(); i != visibility_.end();)
    if (i->first.observer == key || i->first.target == key)
      i = visibility_.erase(i);
    else
      ++i;
  for (auto &owner : observations_)
    owner.second.erase(key);
  for (auto i = team_spots_.begin(); i != team_spots_.end();)
    if (i->first.second == key)
      i = team_spots_.erase(i);
    else
      ++i;
}
void Store::configure_radio() {
  for (auto &entry : actors_) {
    auto &a = entry.second;
    if (a.sample.alive) {
      if (a.radio_retired) {
        observations_.erase(entry.first);
        observer_order_.erase(entry.first);
      }
      a.retired_receivers.clear();
      a.radio_retired = false;
    } else if (!a.radio_retired || now_ < a.vengeance_until) {
      a.radio_retired = true;
      for (const auto &recipient : radio_ranges_)
        if (!(recipient.first == entry.first) && connected(recipient.first, entry.first))
          a.retired_receivers.insert(recipient.first);
    }
  }
  radio_ranges_.clear();
  radio_positions_.clear();
  for (const auto &key : actor_order_) {
    const auto &a = actors_.at(key);
    if (a.sample.alive || now_ < a.vengeance_until) {
      radio_ranges_[key] = a.config.radio;
      radio_positions_[key] = a.sample.pose.position;
    }
  }
  auto raw = radio_ranges_;
  for (auto &entry : radio_ranges_) {
    const auto &a = actors_.at(entry.first);
    double bonus = 0.;
    for (const auto &other : raw) {
      const auto &b = actors_.at(other.first);
      if (other.first != entry.first && a.config.team == b.config.team &&
          radio_link(a, raw.at(entry.first), b, other.second))
        bonus = std::max(bonus, b.config.relay);
    }
    entry.second *= 1. + bonus;
  }
  for (auto i = observations_.begin(); i != observations_.end();) {
    if (!radio_ranges_.count(i->first) && !actors_.count(i->first)) {
      observer_order_.erase(i->first);
      i = observations_.erase(i);
      continue;
    }
    for (auto j = i->second.begin(); j != i->second.end();)
      if (j->second.deadline <= now_)
        j = i->second.erase(j);
      else
        ++j;
    ++i;
  }
}
bool Store::connected(const ActorKey &a, const ActorKey &b) const {
  if (a == b)
    return true;
  auto ar = radio_ranges_.find(a), br = radio_ranges_.find(b);
  if (ar == radio_ranges_.end() || br == radio_ranges_.end() ||
      actors_.at(a).config.team != actors_.at(b).config.team ||
      ar->second <= 0. || br->second <= 0.)
    return false;
  const auto &left = radio_positions_.at(a), &right = radio_positions_.at(b);
  double squared = 0.;
  for (int i = 0; i < 3; ++i) {
    double d = left[i] - right[i];
    squared += d * d;
  }
  double reach = ar->second + br->second;
  return squared <= reach * reach;
}
bool Store::received_from(const ActorKey &recipient, const ActorKey &source) const {
  if (!radio_ranges_.count(recipient))
    return false;
  auto owner = actors_.find(source);
  if (owner == actors_.end())
    return false;
  if (!owner->second.sample.alive &&
      owner->second.config.team == actors_.at(recipient).config.team &&
      owner->second.retired_receivers.count(recipient))
    return true;
  return connected(recipient, source);
}
void Store::observe(const ActorKey &source, const ActorKey &target,
                    double sampled, double duration, const PoseSample &pose) {
  if (!observations_.count(source))
    observer_order_.add(source, actors_.at(source).config.python_hash);
  auto &entry = observations_[source][target];
  entry.deadline = std::max(entry.deadline, sampled + duration);
  entry.sampled_at = sampled;
  entry.pose = pose;
  entry.direct = true;
  auto &team = team_spots_[{actors_.at(source).config.team, target}];
  team.deadline = std::max(team.deadline, sampled + clamp(duration, 0., 14.));
  team.sampled_at = sampled;
  team.pose = pose;
  events_.push_back({source, target, sampled, duration, pose});
}
void Store::hidden(const ActorKey &s, const ActorKey &t) {
  auto i = observations_.find(s);
  if (i != observations_.end()) {
    auto j = i->second.find(t);
    if (j != i->second.end())
      j->second.direct = false;
  }
}
Contact Store::radio_contact(const ActorKey &s, const ActorKey &t,
                             double now) const {
  Contact result;
  result.target = t;
  double deadline = 0., fresh = 0.;
  bool has_fresh = false;
  const RadioObservation *latest = nullptr;
  for (const auto &owner : observer_order_.keys()) {
    if (!received_from(s, owner))
      continue;
    auto i = observations_.find(owner);
    if (i == observations_.end())
      continue;
    auto j = i->second.find(t);
    if (j == i->second.end() || j->second.deadline <= now)
      continue;
    const auto &row = j->second;
    deadline = std::max(deadline, row.deadline);
    if (!latest || row.sampled_at > latest->sampled_at)
      latest = &row;
    if (row.direct && (!has_fresh || row.sampled_at > fresh)) {
      fresh = row.sampled_at;
      has_fresh = true;
    }
  }
  if (latest) {
    result.remaining = deadline - now;
    result.fresh = has_fresh && now - fresh <= .5 + 1e-9;
    result.has_pose = true;
    result.pose = latest->pose;
    result.sampled_at = latest->sampled_at;
    result.visible = true;
  }
  return result;
}
std::vector<std::pair<ActorKey, double>> Store::recipient_sources(
    const ActorKey &recipient, const ActorKey &target, double now) const {
  std::vector<std::pair<ActorKey, double>> result;
  if (!radio_ranges_.count(recipient))
    return result;
  for (const auto &owner : observations_) {
    if (!received_from(recipient, owner.first))
      continue;
    auto found = owner.second.find(target);
    if (found != owner.second.end() && found->second.deadline > now)
      result.push_back({owner.first, found->second.deadline - now});
  }
  return result;
}
void Store::backfill() {
  while (static_cast<int>(allowed_.size()) < budget_ &&
         query_next_ < query_order_.size()) {
    auto p = query_order_[query_next_++];
    if (!completed_.count(p))
      allowed_.insert(p);
  }
  while (static_cast<int>(prepare_allowed_.size()) < prepare_budget_ &&
         prepare_next_ < prepare_order_.size()) {
    auto p = prepare_order_[prepare_next_++];
    if (!completed_.count(p))
      prepare_allowed_.insert(p);
  }
}
void Store::completed(const PairKey &p) {
  inflight_.erase(p);
  completed_.insert(p);
  allowed_.erase(p);
  prepare_allowed_.erase(p);
  backfill();
}
void Store::begin(const TickToken &token, const std::vector<ActorKey> &order,
                  int budget, bool asynchronous, bool humans, double now) {
  const bool continuing_frame = frame_open_;
  if (token_.generation &&
      ((token.generation != token_.generation) ||
       (token.round != token_.round) || token.sequence <= token_.sequence))
    throw std::invalid_argument("stale control token");
  token_ = token;
  now_ = now;
  actor_order_ = order;
  if (!continuing_frame) {
    budget_ = std::max(0, budget);
    prepare_budget_ = asynchronous ? budget_ : 0;
    asynchronous_ = asynchronous;
  }
  events_.clear();
  frame_open_ = true;
  for (const auto &key : order) {
    auto &a = actors_.at(key);
    if (!a.has_sample)
      throw std::invalid_argument("missing actor sample");
    if (a.lifecycle_initialized && a.last_alive && !a.sample.alive &&
        a.last_alive_effort)
      a.vengeance_until = now_ + a.config.last_effort_duration;
    if (a.sample.alive) {
      a.vengeance_until = 0.;
      a.last_alive_effort = a.sample.last_effort;
    }
    a.last_alive = a.sample.alive;
    a.lifecycle_initialized = true;
    if (now_ >= a.vengeance_until && !a.sample.alive)
      a.direct_targets.clear();
    if (a.sample.alive) {
      bool moving = std::abs(a.sample.pose.values[9]) > .5;
      if (!continuing_frame) {
        if (moving)
          a.still = false;
        else if (!a.still) {
          a.still = true;
          a.still_since = now_;
        }
      }
      if (key.kind == ActorKind::Human && humans) {
        if (moving)
          a.source_still = false;
        else if (!a.source_still) {
          a.source_still = true;
          a.source_still_since = now_;
        }
      }
    }
  }
  configure_radio();
  // A render callback owns one fair cohort and both query budgets, even
  // when banked physics or burst edges create several simulation slices.
  if (continuing_frame)
    return;
  struct Flags {
    bool human = false, selected = false, fire = false, fresh = false;
  };
  std::map<PairKey, Flags> candidates;
  std::map<PairKey, bool> valid;
  for (const auto &source : order) {
    const auto &s = actors_.at(source);
    if (!s.sample.alive)
      continue;
    for (const auto &target : order) {
      const auto &t = actors_.at(target);
      if (!t.sample.alive || s.config.team == t.config.team)
        continue;
      PairKey p{source, target};
      auto c = visibility_.find(p);
      bool fresh = c == visibility_.end(),
           fire = !fresh && c->second.fire_sequence != t.sample.fire_sequence;
      bool stale = fresh || fire || now_ - c->second.sampled_at >= 1. / 6.;
      valid[p] = stale;
      if (stale &&
          (source.kind == ActorKind::Human ? humans : s.sample.decision_due))
        candidates[p] = {source.kind == ActorKind::Human,
                         s.sample.has_selected && s.sample.selected == target,
                         fire, fresh};
    }
  }
  prior_waiting_.clear();
  parked_.clear();
  std::vector<PairKey> waiting;
  std::set<PairKey> waiting_set;
  for (const auto &p : waiting_)
    if (valid.count(p) && valid.at(p)) {
      prior_waiting_.push_back(p);
      if (candidates.count(p)) {
        waiting.push_back(p);
        waiting_set.insert(p);
      } else
        parked_.push_back(p);
    }
  std::vector<std::vector<PairKey>> cohorts(7);
  for (const auto &p : waiting)
    if (candidates.at(p).human)
      cohorts[0].push_back(p);
  for (const auto &item : candidates) {
    const auto &p = item.first;
    const auto &f = item.second;
    if (f.human) {
      if (!waiting_set.count(p))
        cohorts[1].push_back(p);
    } else if (f.selected)
      cohorts[2].push_back(p);
    else if (f.fire)
      cohorts[3].push_back(p);
    else if (f.fresh)
      cohorts[4].push_back(p);
    else if (!waiting_set.count(p))
      cohorts[6].push_back(p);
  }
  for (const auto &p : waiting) {
    const auto &f = candidates.at(p);
    if (!f.human && !f.selected && !f.fire && !f.fresh)
      cohorts[5].push_back(p);
  }
  order_.clear();
  std::set<PairKey> seen;
  for (const auto &cohort : cohorts)
    for (const auto &p : cohort)
      if (seen.insert(p).second)
        order_.push_back(p);
  for (const auto &p : waiting)
    if (seen.insert(p).second)
      order_.push_back(p);
  for (auto i = inflight_.begin(); i != inflight_.end();)
    if (!valid.count(*i))
      i = inflight_.erase(i);
    else
      ++i;
  query_order_.clear();
  prepare_order_.clear();
  for (const auto &p : order_) {
    if (asynchronous_ && !inflight_.count(p))
      prepare_order_.push_back(p);
    else
      query_order_.push_back(p);
  }
  query_next_ = prepare_next_ = 0;
  allowed_.clear();
  prepare_allowed_.clear();
  preparing_.clear();
  completed_.clear();
  backfill();
}
bool Store::visible(const ActorKey &skey, const ActorKey &tkey,
                    const SightProbe &probe, double &sampled) {
  auto &s = actors_.at(skey);
  auto &t = actors_.at(tkey);
  PairKey p{skey, tkey};
  sampled = now_;
  bool changed = false, fired = false;
  if (t.sample.fire_sequence >= 0) {
    if (!t.fire_initialized || t.sample.fire_sequence < t.fire_sequence) {
      t.fire_initialized = true;
      t.fire_sequence = t.sample.fire_sequence;
      t.fire_until = 0.;
    } else if (t.sample.fire_sequence > t.fire_sequence) {
      t.fire_sequence = t.sample.fire_sequence;
      t.fire_until = now_ + .75;
      changed = true;
    }
    fired = now_ < t.fire_until;
  }
  auto c = visibility_.find(p);
  if (!changed && c != visibility_.end() &&
      c->second.fire_sequence == t.sample.fire_sequence &&
      now_ - c->second.sampled_at < 1. / 6.) {
    sampled = asynchronous_ ? std::min(now_, c->second.sampled_at) : now_;
    return c->second.detected;
  }
  double dist = distance(s.sample.pose.position, t.sample.pose.position);
  bool value = false;
  if (dist <= 50.)
    value = true;
  else if (dist <= 445.) {
    if (!(allowed_.count(p) && budget_ > 0) &&
        !(prepare_allowed_.count(p) && prepare_budget_ > 0))
      return false;
    bool moving = std::abs(t.sample.pose.values[9]) > .5;
    if (moving)
      t.still = false;
    else if (!t.still) {
      t.still = true;
      t.still_since = now_;
    }
    bool binocular = s.source_still && s.config.view_delay >= 0. &&
                     now_ - s.source_still_since >= s.config.view_delay;
    bool net = t.still && (t.config.camo_net_delay < 0. ||
                           now_ - t.still_since >= t.config.camo_net_delay);
    Detection d{dist,
                binocular ? s.config.view_still : s.config.view_moving,
                t.config.camo_still,
                t.config.camo_moving,
                moving,
                fired,
                t.config.camo_add + (net ? t.config.camo_net_add : 0.),
                net ? t.config.camo_net_multiplier : t.config.camo_multiplier,
                t.config.camo_shot};
    if (dist <= detect_distance(d, 0.)) {
      bool world_query = true;
      if (prepare_allowed_.count(p) && prepare_budget_ > 0) {
        --prepare_budget_;
        preparing_.insert(p);
        world_query = false;
      } else if (allowed_.count(p) && budget_ > 0)
        --budget_;
      else
        return false;
      SightReply reply =
          probe(SightRequest{skey, tkey, now_, t.sample.fire_sequence, d,
                             world_query});
      if (reply.status == QueryStatus::Pending) {
        inflight_.insert(p);
        if (!preparing_.count(p))
          ++budget_;
        allowed_.erase(p);
        prepare_allowed_.erase(p);
        backfill();
        return false;
      }
      if (reply.has_detection) {
        value = reply.detected;
        sampled = reply.sampled_at;
      } else
        value = reply.status == QueryStatus::Clear &&
                dist <= detect_distance(d, reply.foliage);
    }
  }
  visibility_[p] = {sampled, value, t.sample.fire_sequence};
  completed(p);
  if (visibility_.size() > 1024) {
    std::vector<std::pair<double, PairKey>> old;
    for (const auto &row : visibility_)
      old.push_back({row.second.sampled_at, row.first});
    std::stable_sort(old.begin(), old.end(), [](const auto &a, const auto &b) {
      return a.first < b.first;
    });
    for (std::size_t i = 0; i < 256; ++i)
      visibility_.erase(old[i].second);
  }
  if (!asynchronous_)
    sampled = now_;
  return value;
}
std::vector<Contact> Store::contacts(const ActorKey &source,
                                     const SightProbe &probe) {
  if (!frame_open_)
    throw std::logic_error("control frame closed");
  const auto &s = actors_.at(source);
  note_source_stillness(source, now_, s.sample.pose.values[9]);
  std::vector<Contact> result;
  // Original contact order is all humans followed by bots in roster order.
  for (int phase = 0; phase < 2; ++phase)
    for (const auto &target : actor_order_) {
      const auto &t = actors_.at(target);
      if ((target.kind == ActorKind::Human) != (phase == 0) ||
          target == source || !t.sample.alive || s.config.team == t.config.team)
        continue;
      double sampled;
      bool direct = visible(source, target, probe, sampled);
      if (direct)
        observe(source, target, sampled, 10., t.sample.pose);
      else
        hidden(source, target);
      Contact contact = radio_contact(source, target, now_);
      contact.direct = direct;
      contact.fresh = direct || contact.fresh;
      if (direct) {
        contact.visible = true;
        contact.has_pose = true;
        contact.pose = t.sample.pose;
        contact.sampled_at = sampled;
      }
      result.push_back(contact);
    }
  return result;
}
void Store::observe_humans(const SightProbe &probe) {
  for (const auto &source : actor_order_) {
    if (source.kind != ActorKind::Human)
      continue;
    auto &s = actors_.at(source);
    std::set<ActorKey> direct_targets;
    if (!s.sample.alive && now_ < s.vengeance_until)
      direct_targets = s.direct_targets;
    for (int phase = 0; phase < 2; ++phase)
      for (const auto &target : actor_order_) {
        const auto &t = actors_.at(target);
        if ((target.kind == ActorKind::Human) != (phase == 0) ||
            !t.sample.alive || s.config.team == t.config.team)
          continue;
        double sampled = now_;
        bool direct = s.sample.alive ? visible(source, target, probe, sampled)
                                     : direct_targets.count(target);
        if (!direct) {
          hidden(source, target);
          continue;
        }
        direct_targets.insert(target);
        double duration = 10.;
        if (s.sample.alive && s.sample.designated) {
          double dx = t.sample.pose.position[0] - s.sample.pose.position[0],
                 dz = t.sample.pose.position[2] - s.sample.pose.position[2];
          double gun = (s.sample.pose.mask & (1u << 6))
                           ? s.sample.pose.values[6]
                           : s.sample.pose.values[3];
          if (dx * dx + dz * dz <= .000001 ||
              std::abs(angle(std::atan2(dx, dz), gun)) <= pi / 36. + 1e-9)
            duration = s.config.designated_duration;
        }
        observe(source, target, sampled, duration, t.sample.pose);
      }
    if (s.sample.alive)
      s.direct_targets = direct_targets;
  }
}
std::vector<Observation> Store::take_observations() {
  auto result = std::move(events_);
  events_.clear();
  return result;
}
std::vector<TeamContact> Store::team_contacts() const {
  std::vector<TeamContact> result;
  for (const auto &row : team_spots_)
    if (row.second.deadline > now_)
      result.push_back({row.first.first, row.first.second,
                        std::min(14., row.second.deadline - now_),
                        row.second.pose});
  return result;
}
void Store::finish() {
  if (!frame_open_)
    return;
  std::set<PairKey> unfinished(parked_.begin(), parked_.end());
  for (const auto &p : order_)
    if (!completed_.count(p))
      unfinished.insert(p);
  waiting_.clear();
  std::set<PairKey> seen;
  for (const auto &p : prior_waiting_)
    if (unfinished.count(p) && seen.insert(p).second)
      waiting_.push_back(p);
  for (const auto &p : order_)
    if (unfinished.count(p) && seen.insert(p).second)
      waiting_.push_back(p);
  frame_open_ = false;
}
} // namespace control
} // namespace offline_simulation
