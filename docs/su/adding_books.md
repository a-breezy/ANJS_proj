# Adding books (super-users)

## How to add a book
To add a book, open the Add book tab on the bottom bar, fill in the form and press Add book. Only super-users can add a book. A new book appears in Home, the category chips, search and the Ask catalogue straight away, without restarting the app.

## Required fields
Every book needs a title, an author, a price in US dollars, a category and a description. The year first published is optional. A price must be above $0.00, like 12.99. For the category, pick an existing shelf or type a new one.

## Find online
Find online looks up the title and author on Open Library and fills in the description and the year. If Open Library finds no match, has no English description, or cannot be reached, the form says so and you can write the description yourself.

## Write with AI
Write with AI asks the local model for a short description from the title, author and category. It needs Ollama running. Read what it wrote before saving.

## Duplicate check
The app refuses a book whose title and author are already in the catalogue, ignoring case and spacing. The form checks every field again before saving, however it was filled in.

## Saving
Nothing is saved until you press Add book. Books are saved to catalog/user_books.json with ids from 1,000,000 up, so they never clash with the built-in catalogue. After saving you can press View book.

## Add a book through the Ask assistant
In the Ask tab, tell the assistant about the book, for example: add the book Dune by Frank Herbert for $12.99 in Science Fiction with a short description. You can also press Use the assistant on the Add book page.

## Missing details
The assistant must ask for any missing required field before drafting the book. It asks only for what is missing, never invents a title, author or price, and writes a description only if you ask. When it has everything, the app fills in the Add book form for you to check. The book is not added until you press Add book.
