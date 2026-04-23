from flask import Flask, render_template, request, jsonify, session
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
import os
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'velo07-secret-key-change-in-production')

# БЕРЁМ ССЫЛКУ НА БАЗУ ИЗ ПЕРЕМЕННОЙ ОКРУЖЕНИЯ
database_url = os.environ.get('DATABASE_URL')
if database_url and database_url.startswith('postgres://'):
    database_url = database_url.replace('postgres://', 'postgresql://', 1)

app.config['SQLALCHEMY_DATABASE_URI'] = database_url or 'sqlite:///velo07.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

# --- КОНСТАНТЫ ---
SYSTEM_PASSWORD = "0907"
SECRET_WORD = "КАЙРАТ07"
ADMIN_PASSWORD = "070907"  # В реальном проекте хранить в БД с хешем

# --- ТАБЛИЦЫ ---
class Stock(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    quantity = db.Column(db.Integer, default=0)

class Part(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    barcode = db.Column(db.String(50), unique=True)
    name = db.Column(db.String(100))
    price = db.Column(db.Float, default=0)
    stock_id = db.Column(db.Integer, db.ForeignKey('stock.id'))

class WorkRecord(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    master = db.Column(db.String(50))
    work_price = db.Column(db.Float, default=0)
    parts_price = db.Column(db.Float, default=0)
    discount = db.Column(db.Float, default=0)
    date = db.Column(db.DateTime, default=datetime.now)  # Изменено на DateTime
    total = db.Column(db.Float)

class OrderPart(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('work_record.id'))
    part_id = db.Column(db.Integer, db.ForeignKey('part.id'))
    quantity = db.Column(db.Integer, default=1)
    price_at_time = db.Column(db.Float, default=0)

# --- АВТОРИЗАЦИЯ ---
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('authenticated'):
            return jsonify({'error': 'Unauthorized'}), 401
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('is_admin'):
            return jsonify({'error': 'Admin access required'}), 403
        return f(*args, **kwargs)
    return decorated_function

@app.route('/api/auth/login', methods=['POST'])
def login():
    data = request.json
    password = data.get('password')
    
    if password == SYSTEM_PASSWORD:
        session['authenticated'] = True
        session['is_admin'] = False
        return jsonify({'success': True, 'is_admin': False})
    elif password == ADMIN_PASSWORD:
        session['authenticated'] = True
        session['is_admin'] = True
        return jsonify({'success': True, 'is_admin': True})
    
    return jsonify({'error': 'Неверный пароль'}), 401

@app.route('/api/auth/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({'success': True})

@app.route('/api/auth/change-admin-password', methods=['POST'])
def change_admin_password():
    data = request.json
    secret_word = data.get('secret_word')
    new_password = data.get('new_password')
    
    if secret_word != SECRET_WORD:
        return jsonify({'error': 'Неверное секретное слово'}), 401
    
    if not new_password or len(new_password) < 3:
        return jsonify({'error': 'Пароль должен быть минимум 3 символа'}), 400
    
    global ADMIN_PASSWORD
    ADMIN_PASSWORD = new_password
    
    return jsonify({'success': True})

@app.route('/api/auth/check', methods=['GET'])
def check_auth():
    return jsonify({
        'authenticated': session.get('authenticated', False),
        'is_admin': session.get('is_admin', False)
    })

# --- СОЗДАНИЕ ТАБЛИЦ ---
with app.app_context():
    db.create_all()

@app.route('/')
def index():
    return render_template('index.html')

# --- ПОИСК ЗАПЧАСТЕЙ ---
@app.route('/api/parts/search')
def search_parts():
    q = request.args.get('q', '')
    if not q:
        return jsonify([])
    
    parts = Part.query.filter(
        (Part.barcode.contains(q)) | (Part.name.contains(q))
    ).limit(10).all()
    
    result = []
    for p in parts:
        stock = Stock.query.get(p.stock_id)
        result.append({
            'id': p.id,
            'barcode': p.barcode,
            'name': p.name,
            'price': p.price,
            'stock': stock.quantity if stock else 0,
            'stock_id': p.stock_id
        })
    return jsonify(result)

# --- ПРОВЕРКА ОСТАТКОВ ---
@app.route('/api/parts/check-stock/<int:part_id>')
def check_stock(part_id):
    part = Part.query.get(part_id)
    if not part:
        return jsonify({'error': 'Не найдено'}), 404
    
    stock = Stock.query.get(part.stock_id)
    return jsonify({
        'part_id': part_id,
        'quantity': stock.quantity if stock else 0
    })

# --- ДОБАВИТЬ ЗАКАЗ ---
@app.route('/api/add', methods=['POST'])
def add_record():
    try:
        data = request.json
        master = data['master']
        work_price = float(data.get('work_price', 0))
        discount = max(0, float(data.get('discount', 0)))  # Не может быть отрицательной
        parts = data.get('parts', [])
        
        parts_total = 0
        
        # Блокировка строк для избежания гонки
        for p in parts:
            part = Part.query.get(p['id'])
            if part:
                stock = Stock.query.with_for_update().get(part.stock_id)
                if stock:
                    if stock.quantity < p['quantity']:
                        db.session.rollback()
                        return jsonify({'error': f'Недостаточно {part.name}'}), 400
                    stock.quantity -= p['quantity']
                    parts_total += part.price * p['quantity']
        
        total = work_price + parts_total - discount
        record = WorkRecord(
            master=master,
            work_price=work_price,
            parts_price=parts_total,
            discount=discount,
            total=total,
            date=datetime.now()
        )
        db.session.add(record)
        db.session.flush()
        
        for p in parts:
            part = Part.query.get(p['id'])
            order_part = OrderPart(
                order_id=record.id,
                part_id=p['id'],
                quantity=p['quantity'],
                price_at_time=part.price if part else 0
            )
            db.session.add(order_part)
        
        db.session.commit()
        return jsonify({'success': True, 'id': record.id})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

# --- ПОЛУЧИТЬ ЗАКАЗ ---
@app.route('/api/order/<int:order_id>', methods=['GET'])
def get_order(order_id):
    record = WorkRecord.query.get(order_id)
    if not record:
        return jsonify({'error': 'Не найден'}), 404
    
    order_parts = OrderPart.query.filter_by(order_id=order_id).all()
    parts_list = []
    
    for op in order_parts:
        part = Part.query.get(op.part_id)
        parts_list.append({
            'id': op.part_id,
            'name': part.name if part else '?',
            'barcode': part.barcode if part else '',
            'price': op.price_at_time,
            'quantity': op.quantity
        })
    
    return jsonify({
        'id': record.id,
        'master': record.master,
        'work_price': record.work_price,
        'parts_price': record.parts_price,
        'discount': record.discount,
        'parts': parts_list,
        'total': record.total,
        'date': record.date.strftime("%Y-%m-%d %H:%M") if record.date else ''
    })

# --- ОБНОВИТЬ ЗАКАЗ ---
@app.route('/api/order/<int:order_id>', methods=['PUT'])
def update_order(order_id):
    try:
        data = request.json
        record = WorkRecord.query.get(order_id)
        if not record:
            return jsonify({'error': 'Не найден'}), 404
        
        # Возвращаем старые запчасти на склад
        old_parts = OrderPart.query.filter_by(order_id=order_id).all()
        for op in old_parts:
            part = Part.query.get(op.part_id)
            if part:
                stock = Stock.query.with_for_update().get(part.stock_id)
                if stock:
                    stock.quantity += op.quantity
            db.session.delete(op)
        
        record.work_price = float(data.get('work_price', 0))
        record.discount = max(0, float(data.get('discount', 0)))
        
        parts = data.get('parts', [])
        parts_total = 0
        
        for p in parts:
            part = Part.query.get(p['id'])
            if part:
                stock = Stock.query.with_for_update().get(part.stock_id)
                if stock:
                    if stock.quantity < p['quantity']:
                        db.session.rollback()
                        return jsonify({'error': f'Недостаточно {part.name}'}), 400
                    stock.quantity -= p['quantity']
                    parts_total += part.price * p['quantity']
                
                order_part = OrderPart(
                    order_id=order_id,
                    part_id=p['id'],
                    quantity=p['quantity'],
                    price_at_time=part.price
                )
                db.session.add(order_part)
        
        record.parts_price = parts_total
        record.total = record.work_price + parts_total - record.discount
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

# --- УДАЛИТЬ ЗАКАЗ ---
@app.route('/api/order/<int:order_id>', methods=['DELETE'])
def delete_order(order_id):
    try:
        record = WorkRecord.query.get(order_id)
        if not record:
            return jsonify({'error': 'Не найден'}), 404
        
        order_parts = OrderPart.query.filter_by(order_id=order_id).all()
        for op in order_parts:
            part = Part.query.get(op.part_id)
            if part:
                stock = Stock.query.with_for_update().get(part.stock_id)
                if stock:
                    stock.quantity += op.quantity
            db.session.delete(op)
        
        db.session.delete(record)
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

# --- СТАТИСТИКА ---
@app.route('/api/stats', methods=['POST'])
def get_stats_by_date():
    try:
        data = request.json
        start = data.get('start_date')
        end = data.get('end_date')
        
        # Преобразуем строки в datetime
        start_date = datetime.strptime(start, "%Y-%m-%d")
        end_date = datetime.strptime(end, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        
        records = WorkRecord.query.filter(
            WorkRecord.date >= start_date,
            WorkRecord.date <= end_date
        ).order_by(WorkRecord.date.desc()).all()
        
        result = []
        total_work = 0
        total_parts = 0
        total_revenue = 0
        
        # Динамическая статистика по всем мастерам
        masters_stats = {}
        
        for r in records:
            order_parts = OrderPart.query.filter_by(order_id=r.id).all()
            parts_list = []
            
            for op in order_parts:
                part = Part.query.get(op.part_id)
                parts_list.append({
                    'name': part.name if part else '?',
                    'barcode': part.barcode if part else '',
                    'price': op.price_at_time,
                    'quantity': op.quantity
                })
            
            total_work += r.work_price
            total_parts += r.parts_price
            total_revenue += r.total
            
            # Статистика по мастерам (динамическая)
            if r.master not in masters_stats:
                masters_stats[r.master] = {'work': 0, 'parts': 0, 'total': 0, 'orders': 0}
            
            masters_stats[r.master]['work'] += r.work_price
            masters_stats[r.master]['parts'] += r.parts_price
            masters_stats[r.master]['total'] += r.total
            masters_stats[r.master]['orders'] += 1
            
            result.append({
                'id': r.id,
                'master': r.master,
                'work_price': r.work_price,
                'parts_price': r.parts_price,
                'discount': r.discount,
                'parts': parts_list,
                'total': r.total,
                'profit': r.total,
                'date': r.date.strftime("%Y-%m-%d %H:%M")
            })
        
        return jsonify({
            'orders': result,
            'summary': {
                'total_work': total_work,
                'total_parts': total_parts,
                'total_revenue': total_revenue,
                'total_orders': len(records)
            },
            'masters': masters_stats
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# --- ВЕСЬ СКЛАД ---
@app.route('/api/stock', methods=['GET'])
def get_stock():
    items = Stock.query.all()
    result = []
    for item in items:
        part = Part.query.filter_by(stock_id=item.id).first()
        result.append({
            'id': item.id,
            'name': item.name,
            'barcode': part.barcode if part else '',
            'price': part.price if part else 0,
            'quantity': item.quantity
        })
    return jsonify(result)

# --- ОДНА ЗАПЧАСТЬ ---
@app.route('/api/stock/<int:stock_id>', methods=['GET'])
def get_stock_item(stock_id):
    stock = Stock.query.get(stock_id)
    if not stock:
        return jsonify({'error': 'Не найдено'}), 404
    
    part = Part.query.filter_by(stock_id=stock_id).first()
    return jsonify({
        'id': stock.id,
        'name': stock.name,
        'barcode': part.barcode if part else '',
        'price': part.price if part else 0,
        'quantity': stock.quantity
    })

# --- ОБНОВИТЬ ЗАПЧАСТЬ ---
@app.route('/api/stock/<int:stock_id>', methods=['PUT'])
def update_stock_item(stock_id):
    try:
        data = request.json
        stock = Stock.query.get(stock_id)
        if not stock:
            return jsonify({'error': 'Не найдено'}), 404
        
        part = Part.query.filter_by(stock_id=stock_id).first()
        
        stock.name = data.get('name', stock.name)
        stock.quantity = max(0, int(data.get('quantity', stock.quantity)))
        
        if part:
            part.barcode = data.get('barcode', part.barcode)
            part.name = data.get('name', part.name)
            part.price = max(0, float(data.get('price', part.price)))
        
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

# --- УДАЛИТЬ ЗАПЧАСТЬ ---
@app.route('/api/stock/<int:stock_id>', methods=['DELETE'])
def delete_stock_item(stock_id):
    try:
        stock = Stock.query.get(stock_id)
        if not stock:
            return jsonify({'error': 'Не найдено'}), 404
        
        part = Part.query.filter_by(stock_id=stock_id).first()
        
        if part:
            used = OrderPart.query.filter_by(part_id=part.id).first()
            if used:
                return jsonify({'error': 'Запчасть используется в заказах'}), 400
            db.session.delete(part)
        
        db.session.delete(stock)
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

# --- ДОБАВИТЬ ЗАПЧАСТЬ ---
@app.route('/api/stock/add', methods=['POST'])
def add_stock_item():
    try:
        data = request.json
        name = data.get('name')
        barcode = data.get('barcode')
        price = max(0, float(data.get('price', 0)))
        quantity = max(0, int(data.get('quantity', 0)))
        
        if not name or not barcode:
            return jsonify({'error': 'Заполните все поля'}), 400
        
        if Part.query.filter_by(barcode=barcode).first():
            return jsonify({'error': 'Штрихкод уже существует'}), 400
        
        stock = Stock(name=name, quantity=quantity)
        db.session.add(stock)
        db.session.flush()
        
        part = Part(
            barcode=barcode,
            name=name,
            price=price,
            stock_id=stock.id
        )
        db.session.add(part)
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

# --- ИЗМЕНИТЬ КОЛИЧЕСТВО ---
@app.route('/api/stock/update', methods=['POST'])
def update_stock():
    try:
        data = request.json
        item = Stock.query.with_for_update().get(data.get('id'))
        if not item:
            return jsonify({'error': 'Не найдено'}), 404
        
        amount = int(data.get('amount', 0))
        if data.get('type') == 'add':
            item.quantity += amount
        elif data.get('type') == 'remove':
            if item.quantity >= amount:
                item.quantity -= amount
            else:
                return jsonify({'error': 'Недостаточно на складе'}), 400
        
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)