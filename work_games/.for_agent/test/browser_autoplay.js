(() => {
  const cs = window.__game.cs;
  const canvas = document.getElementById('game');
  const A = {
    running: false, result: null, log: [], mode: 'idle', stopFlag: false,
    visited: new Set(), doorMap: {}, lastBack: null, keys: {}, maxBulletsSeen: 0,
    sleep(ms) { return new Promise((r) => setTimeout(r, ms)); },
    setKey(code, key, on) {
      if (!!this.keys[code] === on) return;
      this.keys[code] = on;
      window.dispatchEvent(new KeyboardEvent(on ? 'keydown' : 'keyup', { code, key, bubbles: true }));
    },
    release() {
      this.setKey('KeyW', 'w', false);
      this.setKey('KeyA', 'a', false);
      this.setKey('KeyS', 's', false);
      this.setKey('KeyD', 'd', false);
      this.mouseUp();
    },
    mouseDown() {
      if (this._down) return;
      this._down = true;
      canvas.dispatchEvent(new MouseEvent('mousedown', { button: 0, bubbles: true }));
    },
    mouseUp() {
      if (!this._down) return;
      this._down = false;
      window.dispatchEvent(new MouseEvent('mouseup', { button: 0, bubbles: true }));
    },
    press(code, key) {
      window.dispatchEvent(new KeyboardEvent('keydown', { code, key, bubbles: true }));
    },
    aimAt(wx, wy) {
      const c = window.__game.cs;
      const rect = canvas.getBoundingClientRect();
      const cx = rect.left + (wx / c.room.w) * rect.width;
      const cy = rect.top + (wy / c.room.h) * rect.height;
      window.dispatchEvent(new PointerEvent('pointermove', { clientX: cx, clientY: cy, bubbles: true }));
    },
    solid(room, tx, ty, locked) {
      if (tx < 0 || ty < 0 || tx >= room.w || ty >= room.h) return true;
      if (room.solid[ty][tx]) return true;
      if (locked && room.doorTiles.has(`${tx},${ty}`)) return true;
      return false;
    },
    findPath(room, sx, sy, tx, ty, locked) {
      const W = room.w, H = room.h;
      const s = [Math.floor(sx), Math.floor(sy)], g = [tx, ty];
      if (s[0] === g[0] && s[1] === g[1]) return [];
      const q = [s];
      const prev = new Map();
      const key = (x, y) => x + ',' + y;
      prev.set(key(s[0], s[1]), null);
      let found = false;
      while (q.length) {
        const [x, y] = q.shift();
        if (x === g[0] && y === g[1]) { found = true; break; }
        for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
          const nx = x + dx, ny = y + dy;
          if (nx < 0 || ny < 0 || nx >= W || ny >= H) continue;
          const k = key(nx, ny);
          if (prev.has(k)) continue;
          const isGoal = nx === g[0] && ny === g[1];
          if (!isGoal && this.solid(room, nx, ny, locked)) continue;
          prev.set(k, key(x, y));
          q.push([nx, ny]);
        }
      }
      if (!found) return null;
      const path = [];
      let cur = key(g[0], g[1]);
      while (cur && cur !== key(s[0], s[1])) {
        const [x, y] = cur.split(',').map(Number);
        path.push([x, y]);
        cur = prev.get(cur);
      }
      path.reverse();
      return path;
    },
    async walkTo(tx, ty, timeout = 4000, stopOnRoomChange = true) {
      const c = window.__game.cs;
      const startRoom = c.room.id;
      const t0 = performance.now();
      while (performance.now() - t0 < timeout) {
        if (c.phase === 'defeat') break;
        if (stopOnRoomChange && c.room.id !== startRoom) break;
        const self = c.latest.players.find((p) => p.id === c.myId);
        if (!self || self.dn) break;
        const sx = c.pred.x, sy = c.pred.y;
        if (Math.hypot(sx - (tx + 0.5), sy - (ty + 0.5)) < 0.16) break;
        const path = this.findPath(c.room, sx, sy, tx, ty, !!c.latest.locked);
        if (!path || !path.length) break;
        const [nx, ny] = path[0];
        const ddx = (nx + 0.5) - sx, ddy = (ny + 0.5) - sy;
        this.setKey('KeyD', 'd', ddx > 0.12);
        this.setKey('KeyA', 'a', ddx < -0.12);
        this.setKey('KeyS', 's', ddy > 0.12);
        this.setKey('KeyW', 'w', ddy < -0.12);
        await this.sleep(35);
      }
      this.setKey('KeyW', 'w', false);
      this.setKey('KeyA', 'a', false);
      this.setKey('KeyS', 's', false);
      this.setKey('KeyD', 'd', false);
    },
    doorTile(room, d) {
      const mx = Math.floor(room.w / 2), my = Math.floor(room.h / 2);
      if (d === 'N') return [mx, 0];
      if (d === 'S') return [mx, room.h - 1];
      if (d === 'W') return [0, my];
      return [room.w - 1, my];
    },
    async goDoor(dir) {
      const c = window.__game.cs;
      const old = c.room.id;
      const [tx, ty] = this.doorTile(c.room, dir);
      await this.walkTo(tx, ty, 5000, true);
      const keymap = { N: ['KeyW', 'w'], E: ['KeyD', 'd'], S: ['KeyS', 's'], W: ['KeyA', 'a'] };
      const [code, key] = keymap[dir];
      const t0 = performance.now();
      this.setKey(code, key, true);
      while (performance.now() - t0 < 1500) {
        if (c.room.id !== old) break;
        await this.sleep(35);
      }
      this.release();
      await this.sleep(150);
      const moved = c.room.id !== old;
      if (moved) this.log.push(`door ${dir}: ${old} -> ${c.room.id} (${c.room.type}${c.room.subtype ? '/' + c.room.subtype : ''})`);
      return moved;
    },
    async adminSetOwn(vals) {
      const c = window.__game.cs;
      const self = c.latest.players.find((p) => p.id === c.myId);
      const name = self ? self.n : null;
      document.getElementById('menu-btn').click();
      document.getElementById('players-btn').click();
      await this.sleep(180);
      const row = [...document.querySelectorAll('#players-list .prow')].find((r) => r.textContent.includes(name));
      if (!row) {
        document.getElementById('players-close').click();
        document.getElementById('menu-close').click();
        return false;
      }
      for (const [k, v] of Object.entries(vals)) {
        const inp = row.querySelector(`input[data-field="${k}"]`);
        if (!inp) continue;
        inp.value = String(v);
        inp.dispatchEvent(new Event('input', { bubbles: true }));
      }
      row.querySelector('button').click();
      await this.sleep(220);
      document.getElementById('players-close').click();
      document.getElementById('menu-close').click();
      return true;
    },
    async fight(limitMs) {
      const c = window.__game.cs;
      const t0 = performance.now();
      let isDown = false;
      while (performance.now() - t0 < limitMs) {
        if (c.phase === 'defeat') { isDown = true; break; }
        const self = c.latest.players.find((p) => p.id === c.myId);
        if (!self || self.dn) { isDown = true; break; }
        if (!c.latest.locked) break;
        if (self.hp < 75) {
          this.release();
          await this.adminSetOwn({ hp: 140 });
          continue;
        }
        const enemies = c.latest.enemies;
        this.maxBulletsSeen = Math.max(this.maxBulletsSeen, (c.latest.bullets || []).length);
        if (!enemies.length) { await this.sleep(100); continue; }
        let best = enemies[0], bd = 1e9;
        for (const e of enemies) {
          const d = Math.hypot(e.x - self.x, e.y - self.y);
          if (d < bd) { bd = d; best = e; }
        }
        const sx = c.pred.x + c.corr.x, sy = c.pred.y + c.corr.y;
        const dx = best.x - sx, dy = best.y - sy;
        this.aimAt(best.x, best.y);
        const armed = c.latest.you.weapons.some(Boolean);
        const attackRange = armed ? 99 : 1.2;
        if (bd < attackRange) {
          this.setKey('KeyW', 'w', false);
          this.setKey('KeyA', 'a', false);
          this.setKey('KeyS', 's', false);
          this.setKey('KeyD', 'd', false);
        } else {
          const path = this.findPath(c.room, sx, sy, Math.floor(best.x), Math.floor(best.y), true);
          let tx, ty;
          if (path && path.length) { tx = path[0][0] + 0.5; ty = path[0][1] + 0.5; }
          else { tx = best.x; ty = best.y; }
          const ddx = tx - sx, ddy = ty - sy;
          this.setKey('KeyD', 'd', ddx > 0.12);
          this.setKey('KeyA', 'a', ddx < -0.12);
          this.setKey('KeyS', 's', ddy > 0.12);
          this.setKey('KeyW', 'w', ddy < -0.12);
        }
        if (armed || bd < 1.35) this.mouseDown(); else this.mouseUp();
        await this.sleep(45);
      }
      this.release();
      return { down: isDown, cleared: !c.latest.locked, kills: c.latest.you.stats.kills, enemies: c.latest.enemies.length };
    },
    async handleSafe() {
      const c = window.__game.cs;
      const objs = (c.latest.objects || []).filter((o) => o.st === 0);
      for (const o of objs) {
        if (o.k === 'shop_offer' && o.w && c.latest.you.coins >= o.price) {
          this.log.push(`buy ${o.w} for ${o.price}`);
          await this.walkTo(Math.floor(o.x), Math.floor(o.y), 3500);
          this.press('KeyE', 'e');
          await this.sleep(350);
          if (c.latest.you.weapons.some(Boolean)) return true;
        } else if (o.k === 'chest') {
          this.log.push('open chest');
          await this.walkTo(Math.floor(o.x), Math.floor(o.y), 3500);
          this.press('KeyE', 'e');
          await this.sleep(400);
        }
      }
      await this.sleep(150);
      const pks = (c.latest.pickups || []).filter((p) => p.k === 'weapon' || p.k === 'item');
      pks.sort((a, b) => (a.k === 'weapon' ? -1 : 1) - (b.k === 'weapon' ? -1 : 1));
      for (const pk of pks) {
        if (pk.k === 'weapon' && c.latest.you.weapons.every(Boolean)) continue;
        await this.walkTo(Math.floor(pk.x), Math.floor(pk.y), 3000);
        this.press('KeyE', 'e');
        await this.sleep(350);
        if (pk.k === 'weapon' && c.latest.you.weapons.some(Boolean)) return true;
      }
      return false;
    },
    async run(maxRooms, stopOnWeapon = true) {
      this.running = true; this.result = null; this.stopFlag = false;
      this.visited = new Set(); this.doorMap = {}; this.lastBack = null; this.maxBulletsSeen = 0;
      const c = window.__game.cs;
      try {
        for (let n = 0; n < maxRooms && !this.stopFlag; n++) {
          if (c.phase === 'defeat') { this.result = 'defeat'; break; }
          const self = c.latest.players.find((p) => p.id === c.myId) || {};
          const armed = c.latest.you.weapons.some(Boolean);
          this.log.push(`room ${c.room.id} type=${c.room.type}${c.room.subtype ? '/' + c.room.subtype : ''} locked=${c.latest.locked} hp=${self.hp} armed=${armed} weapons=${JSON.stringify(c.latest.you.weapons)}`);
          if (c.latest.locked) {
            const r = await this.fight(22000);
            this.log.push(`fight done cleared=${r.cleared} down=${r.down} kills=${r.kills} enemies=${r.enemies} maxBullets=${this.maxBulletsSeen}`);
            if (r.down) { this.result = 'down'; break; }
            await this.adminSetOwn({ hp: 140 });
            if (!r.cleared) { this.result = 'timeout'; break; }
            if (armed && c.latest.you.weapons.some(Boolean)) { this.result = 'armed_fight_cleared'; break; }
          }
          const got = await this.handleSafe();
          if (got) this.log.push(`got weapon: ${JSON.stringify(c.latest.you.weapons)}`);
          if (stopOnWeapon && c.latest.you.weapons.some(Boolean)) { this.result = 'weapon'; break; }
          if (n >= maxRooms - 1) break;
          const room = c.room;
          let dirs = [...room.doors];
          const unvisited = dirs.filter((d) => {
            const target = this.doorMap[room.id + ':' + d];
            return !target || !this.visited.has(target);
          });
          if (unvisited.length) dirs = unvisited;
          if (dirs.length > 1 && this.lastBack && dirs.includes(this.lastBack)) dirs = dirs.filter((d) => d !== this.lastBack);
          const dir = dirs[Math.floor(Math.random() * dirs.length)];
          const fromId = c.room.id;
          const moved = await this.goDoor(dir);
          if (moved) {
            this.doorMap[fromId + ':' + dir] = c.room.id;
            this.visited.add(fromId);
            this.lastBack = { N: 'S', S: 'N', E: 'W', W: 'E' }[dir];
          } else {
            this.log.push('door move failed ' + dir);
          }
          await this.sleep(150);
        }
        if (!this.result) this.result = 'done';
      } catch (e) {
        this.result = 'error: ' + (e && e.stack ? e.stack : e);
      }
      this.release();
      this.running = false;
    },
  };
  window.__auto = A;
  return { ready: true, room: cs.room && cs.room.id };
})()
