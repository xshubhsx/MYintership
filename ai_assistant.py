"""Local rule-based assistant for StockFlow inventory and sales."""

import re

try:
    from database import get_db, today_str
except ImportError:
    from .database import get_db, today_str


DEVANAGARI = re.compile(r"[\u0900-\u097f]")


def _fetch_products(conn, user_id):
    return conn.execute(
        "SELECT * FROM products WHERE user_id = ? ORDER BY product_name",
        (user_id,),
    ).fetchall()


def _fetch_today_sales(conn, user_id):
    today = today_str()
    items = conn.execute(
        """SELECT bhi.product_name, SUM(bhi.quantity) AS qty_sold,
                  SUM(bhi.total_price) AS total_sales
           FROM billing_history_items bhi
           JOIN billing_history bh ON bh.id = bhi.bill_id AND bh.user_id = bhi.user_id
           WHERE bh.user_id = ? AND bh.bill_date = ?
           GROUP BY bhi.product_name ORDER BY total_sales DESC""",
        (user_id, today),
    ).fetchall()
    totals = conn.execute(
        "SELECT COALESCE(SUM(final_amount), 0) AS total FROM billing_history WHERE user_id = ? AND bill_date = ?",
        (user_id, today),
    ).fetchone()
    return items, totals["total"]


def _normalise(text):
    return re.sub(r"[^\w\s\u0900-\u097f]", " ", text.casefold(), flags=re.UNICODE).strip()


def _contains(text, *terms):
    return any(term in text for term in terms)


def _find_product(products, question):
    folded_question = _normalise(question)
    matches = [
        product for product in products
        if _normalise(product["product_name"]) and _normalise(product["product_name"]) in folded_question
    ]
    return max(matches, key=lambda product: len(product["product_name"])) if matches else None


def _language(question):
    return "indic" if DEVANAGARI.search(question) else "english"


def _answer_in_language(language, english, indic):
    return indic if language == "indic" else english


def answer_question(question: str, user_id: int, history=None) -> str:
    """Answer supported questions locally; all business facts come from this user's DB."""
    question = (question or "").strip()
    if not question:
        return "Please enter a question about your stock, sales, products, or billing."

    q = _normalise(question)
    language = _language(question)
    with get_db() as conn:
        products = _fetch_products(conn, user_id)
        product = _find_product(products, question)

        if q in ("hello", "hi", "hey", "good morning", "good afternoon", "good evening") or _contains(
            q, "नमस्ते", "नमस्कार", "हाय", "नमस्कार"
        ):
            return _answer_in_language(
                language,
                "Hello! I’m StockFlow’s local assistant. I can help with your stock, product prices, low-stock items, sales, and billing.",
                "नमस्कार! मी तुमचा साठा, उत्पादनांच्या किमती, कमी साठा, विक्री आणि बिलिंगबद्दल मदत करू शकतो.",
            )

        if _contains(q, "manage my stock", "manage stock", "stock management", "manage inventory", "साठा कसा", "स्टॉक कैसे", "इन्वेंटरी कैसे"):
            low_count = sum(1 for item in products if item["stock_status"] in ("Low Stock", "Out of Stock"))
            if language == "indic":
                guidance = "नियमितपणे साठा तपासा, कमी साठा असलेल्या वस्तू आधी पुन्हा मागवा, आणि प्रत्येक बिलानंतर प्रमाण जुळवा."
                if low_count:
                    guidance += f" तुमच्या डेटानुसार {low_count} वस्तू कमी साठ्यात किंवा संपल्या आहेत."
                return guidance
            guidance = "Review stock regularly, reorder low-stock products first, and reconcile quantities after each bill."
            if low_count:
                guidance += f" Your records currently show {low_count} low or out-of-stock products."
            return guidance

        if product:
            price_question = _contains(q, "price", "cost", "किंमत", "भाव", "दाम", "कीमत", "मूल्य")
            if price_question:
                return _answer_in_language(
                    language,
                    f"{product['product_name']} is priced at ₹{product['unit_price']:.2f} per unit.",
                    f"{product['product_name']} ची किंमत प्रति नग ₹{product['unit_price']:.2f} आहे.",
                )
            stock_question = _contains(
                q, "stock", "quantity", "available", "in stock", "how many", "साठा", "स्टॉक", "शिल्लक", "किती", "उपलब्ध"
            )
            if stock_question:
                return _answer_in_language(
                    language,
                    f"There are {product['quantity']:g} units of {product['product_name']} in stock ({product['stock_status']}).",
                    f"{product['product_name']} चे {product['quantity']:g} नग साठ्यात आहेत ({product['stock_status']}).",
                )

        if _contains(q, "price of", "stock of", "quantity of", "how much is", "how many", "किंमत", "भाव"):
            return _answer_in_language(
                language,
                f'I could not find a product matching "{question}" in your inventory.',
                f'तुमच्या यादीत "{question}" शी जुळणारे उत्पादन सापडले नाही.',
            )

        if _contains(q, "low stock", "low in stock", "out of stock", "कमी साठा", "साठा कमी", "स्टॉक कम"):
            low = [item for item in products if item["stock_status"] in ("Low Stock", "Out of Stock")]
            if not low:
                return _answer_in_language(language, "No products are currently low or out of stock.", "सध्या कोणत्याही वस्तूंचा साठा कमी किंवा संपलेला नाही.")
            names = ", ".join(f"{item['product_name']} ({item['quantity']:g})" for item in low)
            return _answer_in_language(language, f"Low or out-of-stock products: {names}.", f"कमी साठा किंवा संपलेल्या वस्तू: {names}.")

        if _contains(q, "available products", "list products", "which products", "what products", "उत्पादने कोणती", "वस्तू कोणत्या"):
            if not products:
                return _answer_in_language(language, "There are no products in your inventory yet.", "तुमच्या यादीत अजून कोणतीही उत्पादने नाहीत.")
            names = ", ".join(item["product_name"] for item in products[:30])
            more = f" and {len(products) - 30} more" if len(products) > 30 else ""
            return _answer_in_language(language, f"Your products are: {names}{more}.", f"तुमची उत्पादने: {names}{more}.")

        if _contains(q, "highest quantity", "most stock", "most units", "सर्वाधिक साठा", "जास्त साठा"):
            if not products:
                return _answer_in_language(language, "There are no products in your inventory yet.", "तुमच्या यादीत अजून कोणतीही उत्पादने नाहीत.")
            top = max(products, key=lambda item: item["quantity"])
            return _answer_in_language(
                language,
                f"{top['product_name']} has the highest quantity in stock: {top['quantity']:g} units.",
                f"{top['product_name']} चा साठा सर्वाधिक आहे: {top['quantity']:g} नग.",
            )

        if _contains(q, "sold today", "sales today", "today sales", "आजची विक्री", "आज किती विकले", "आज विक्री"):
            items, total = _fetch_today_sales(conn, user_id)
            if _contains(q, "total", "एकूण", "रक्कम"):
                return _answer_in_language(language, f"Total sales today: ₹{total:.2f}.", f"आजची एकूण विक्री: ₹{total:.2f}.")
            if not items:
                return _answer_in_language(language, "No products have been sold today yet.", "आज अद्याप कोणतीही विक्री नोंदलेली नाही.")
            summary = ", ".join(f"{item['product_name']} ({item['qty_sold']:g} units)" for item in items)
            return _answer_in_language(language, f"Sold today: {summary}.", f"आज विकलेली उत्पादने: {summary}.")

        if _contains(q, "total sales", "sales revenue", "total revenue", "एकूण विक्री", "एकूण कमाई"):
            total = conn.execute(
                "SELECT COALESCE(SUM(final_amount), 0) AS total FROM billing_history WHERE user_id = ?",
                (user_id,),
            ).fetchone()["total"]
            return _answer_in_language(language, f"Total recorded sales: ₹{total:.2f}.", f"नोंदवलेली एकूण विक्री: ₹{total:.2f}.")

        if _contains(q, "highest sales", "top selling", "best selling", "most sold", "सर्वाधिक विक्री", "जास्त विकले"):
            top = conn.execute(
                """SELECT product_name, SUM(quantity) AS qty, SUM(total_price) AS revenue
                   FROM billing_history_items WHERE user_id = ?
                   GROUP BY product_name ORDER BY revenue DESC LIMIT 1""",
                (user_id,),
            ).fetchone()
            if not top:
                return _answer_in_language(language, "No sales have been recorded yet.", "अद्याप विक्रीची नोंद उपलब्ध नाही.")
            return _answer_in_language(
                language,
                f"{top['product_name']} is your top-selling product, with {top['qty']:g} units sold and ₹{top['revenue']:.2f} in recorded sales.",
                f"{top['product_name']} हे सर्वाधिक विकलेले उत्पादन आहे: {top['qty']:g} नग, नोंदवलेली विक्री ₹{top['revenue']:.2f}.",
            )

        if _contains(q, "inventory value", "stock value", "एकूण साठा मूल्य", "साठ्याचे मूल्य"):
            total = sum(item["total_price"] for item in products)
            return _answer_in_language(language, f"Your current inventory value is ₹{total:.2f} across {len(products)} products.", f"{len(products)} उत्पादनांच्या सध्याच्या साठ्याचे मूल्य ₹{total:.2f} आहे.")

        if _contains(q, "bill", "billing", "invoice", "बिल", "इनव्हॉइस"):
            return _answer_in_language(
                language,
                "Open Sell / Billing, choose a product and quantity, add it to the bill, then select Generate Bill. Stock is deducted after a valid bill is saved.",
                "Sell / Billing उघडा, उत्पादन आणि प्रमाण निवडा, बिलात जोडा आणि Generate Bill निवडा. वैध बिल जतन झाल्यावर साठा कमी होतो.",
            )

        if _contains(q, "profit", "नफा", "मुनाफा"):
            return _answer_in_language(
                language,
                "Profit cannot be calculated from the available records because purchase cost and other expenses are not stored separately.",
                "खरेदीची किंमत आणि इतर खर्च स्वतंत्रपणे नोंदलेले नसल्यामुळे उपलब्ध डेटावरून नफा मोजता येत नाही.",
            )

    return _answer_in_language(
        language,
        "I’m StockFlow’s local assistant, not a general-purpose AI service. I can help with stock levels, product prices, low-stock items, recorded sales, inventory value, and billing. Try asking about one of those topics.",
        "मी StockFlow चा स्थानिक सहाय्यक आहे; सर्वसाधारण AI सेवा नाही. मी साठा, उत्पादनांच्या किमती, कमी साठा, नोंदवलेली विक्री, साठ्याचे मूल्य आणि बिलिंगबद्दल मदत करू शकतो. यापैकी एखादा प्रश्न विचारा.",
    )
