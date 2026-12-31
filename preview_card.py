import card

if __name__ == "__main__":
    png = card.make_card({"name": "طارق أحمد", "streak": 5, "best": 12, "points": 340,
                          "next_verse": 51, "weak": [2, 7, 9]})
    with open("card-preview.png", "wb") as f:
        f.write(png)
    print("wrote", len(png))
