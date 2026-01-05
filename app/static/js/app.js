// BimmerScraper Frontend JavaScript

// Show toast notification
function showToast(message, type = 'info') {
    const toast = document.getElementById('toast');
    toast.textContent = message;
    toast.className = `toast show ${type}`;

    setTimeout(() => {
        toast.classList.remove('show');
    }, 4000);
}

// Trigger scraper
async function triggerScrape() {
    const overlay = document.getElementById('loadingOverlay');
    const scrapeBtn = document.getElementById('scrapeBtn');

    overlay.style.display = 'flex';
    scrapeBtn.disabled = true;

    try {
        const response = await fetch('/api/scrape', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            }
        });

        const data = await response.json();

        if (response.ok) {
            const count = data.total_scraped || 0;
            showToast(`Scraping complete! Found ${count} listings.`, 'success');
            // Reload page to show new listings
            setTimeout(() => {
                window.location.reload();
            }, 1500);
        } else {
            showToast(`Error: ${data.detail || 'Scraping failed'}`, 'error');
        }
    } catch (error) {
        showToast(`Error: ${error.message}`, 'error');
    } finally {
        overlay.style.display = 'none';
        scrapeBtn.disabled = false;
    }
}

// Handle filter form submission
document.getElementById('filterForm').addEventListener('submit', function (e) {
    e.preventDefault();

    const formData = new FormData(this);
    const params = new URLSearchParams();

    for (const [key, value] of formData.entries()) {
        if (value) {
            params.append(key, value);
        }
    }

    window.location.href = `/?${params.toString()}`;
});

// Clear filters
function clearFilters() {
    window.location.href = '/';
}

// Auto-refresh stats every 5 minutes
setInterval(async () => {
    try {
        const response = await fetch('/api/v1/listings/stats/summary');
        if (response.ok) {
            const stats = await response.json();
            document.getElementById('totalListings').textContent = stats.total_listings;
            if (stats.price.avg) {
                document.getElementById('avgPrice').textContent = `$${Math.round(stats.price.avg).toLocaleString()}`;
            }
        }
    } catch (error) {
        console.error('Failed to refresh stats:', error);
    }
}, 300000); // 5 minutes

// Initialize on page load
document.addEventListener('DOMContentLoaded', function () {
    // Populate filter values from URL
    const params = new URLSearchParams(window.location.search);

    if (params.get('model')) {
        document.getElementById('model').value = params.get('model');
    }
    if (params.get('year_min')) {
        document.getElementById('yearMin').value = params.get('year_min');
    }
    if (params.get('year_max')) {
        document.getElementById('yearMax').value = params.get('year_max');
    }
    if (params.get('price_max')) {
        document.getElementById('priceMax').value = params.get('price_max');
    }
    if (params.get('sort_by')) {
        document.getElementById('sortBy').value = params.get('sort_by');
    }
});
